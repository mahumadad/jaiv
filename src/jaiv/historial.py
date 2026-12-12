# jaiv:solo-fuente
# Historial: el almacén de eventos (SQLite, solo metadatos) y `jaiv historial`
import contextlib, fcntl, hashlib, json, os, sys, time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from jaiv import HISTORIAL_DIAS, sqlite3
from jaiv.textos import t
from jaiv.config import abrir_estado, asegurar_estado, corta_home, cuentas, historial_de, leer_config, setup
from jaiv.identidad import Identidad, filas_registro
from jaiv.comun import dur, miles
from jaiv.tarjetas import reinicio_epoch
from jaiv.fuentes.claude import FuenteClaude, Seguidor, es_subagente
from jaiv.uso import ESTADO
# jaiv:fin
BUSY_MS = 2000            # cuánto espera una escritura a que otro termine; pasado eso, esa vuelta se salta
TRAMO_B = 1 << 20         # bytes que --indexar lee de un transcript antes de drenar los eventos del seguidor
LOTE_EVENTOS = 20000      # y eventos que junta antes de guardar: una transacción por lote, no por tramo
PREFILTRAR = True         # --indexar no parsea las líneas que no pueden aportar un evento (ver Seguidor.prefiltrar)
INGESTA_TOPE = 5000       # eventos que el panel guarda como mucho por vuelta de refresco: lo demás espera en la cola de su seguidor
HEAD_B = 4096             # el cursor guarda el hash de los primeros bytes del archivo: si cambian, es otro archivo
PURGA_CADA_S = 86400      # la retención se aplica al abrir y desde el panel, como mucho una vez al día
PURGA_VACUUM = 0.25       # y el archivo se compacta si esa purga borró más de esta parte de los eventos (el panel nunca compacta)
DESDE_DIAS = 30           # `jaiv historial` sin --desde lista las sesiones de los últimos 30 días
DIA_S = 86400
MIGRACIONES = ["""
CREATE TABLE sessions (
  provider TEXT NOT NULL, session_id TEXT NOT NULL,
  account TEXT, project TEXT,
  kind TEXT,
  role TEXT,
  cli_version TEXT, first_model TEXT,
  started_ts REAL, last_ts REAL, final_state TEXT,
  PRIMARY KEY (provider, session_id)
) WITHOUT ROWID;
CREATE TABLE events (
  event_id TEXT PRIMARY KEY, ts REAL NOT NULL,
  provider TEXT NOT NULL, account TEXT, session_id TEXT NOT NULL,
  event_type TEXT NOT NULL, tool TEXT, call_id TEXT, status TEXT, category TEXT, model TEXT,
  tok_in INTEGER, tok_cache_read INTEGER, tok_cache_write INTEGER, tok_out INTEGER, ctx INTEGER, dur_ms INTEGER
) WITHOUT ROWID;
CREATE INDEX events_session_ts ON events(provider, session_id, ts);
CREATE INDEX events_ts ON events(ts);
CREATE TABLE relations (
  provider TEXT NOT NULL, child_session_id TEXT NOT NULL,
  parent_provider TEXT NOT NULL, parent_session_id TEXT NOT NULL,
  origin TEXT NOT NULL CHECK (origin IN ('native','registry','env','process','agent_view')),
  confidence TEXT NOT NULL CHECK (confidence IN ('high','medium','low')),
  first_seen REAL, last_seen REAL,
  PRIMARY KEY (provider, child_session_id, origin)
) WITHOUT ROWID;
CREATE TABLE usage_limits (
  ts REAL NOT NULL, provider TEXT NOT NULL, account TEXT NOT NULL,
  window TEXT NOT NULL, used_pct REAL, resets_at REAL,
  PRIMARY KEY (provider, account, window, ts)
) WITHOUT ROWID;
CREATE TABLE cursors (
  source_key TEXT PRIMARY KEY,
  dev INTEGER, ino INTEGER, size INTEGER, offset INTEGER,
  head_sha TEXT,
  updated_ts REAL
) WITHOUT ROWID;
""", """
CREATE INDEX events_cubriente ON events(provider, session_id, event_type, status, tok_in, tok_cache_read, tok_cache_write, tok_out);
"""]
COLS_EVENTO = ("event_id ts provider account session_id event_type tool call_id status category model "
               "tok_in tok_cache_read tok_cache_write tok_out ctx dur_ms").split()
COLS_SESION = "provider session_id account project kind role cli_version first_model started_ts last_ts final_state".split()
COLS_LIMITE = "ts provider account window used_pct resets_at".split()
# un mismo event_id puede volver con contadores mayores (una respuesta sigue creciendo): cada contador se queda con el máximo y lo
# que ya se sabía no se pierde si vuelve vacío. Nunca INSERT OR IGNORE: se quedaría con la primera versión, la más chica.
MAXIMO = lambda c: f"{c} = MAX(COALESCE({c}, excluded.{c}), COALESCE(excluded.{c}, {c}))"
UPSERT_EVENTO = (f"INSERT INTO events({', '.join(COLS_EVENTO)}) VALUES ({', '.join('?' * len(COLS_EVENTO))}) "
                 "ON CONFLICT(event_id) DO UPDATE SET ts = MIN(ts, excluded.ts), "
                 + ", ".join(f"{c} = COALESCE(excluded.{c}, {c})" for c in "account tool call_id status category model".split()) + ", "
                 + ", ".join(MAXIMO(c) for c in "tok_in tok_cache_read tok_cache_write tok_out ctx dur_ms".split()))
UPSERT_SESION = (f"INSERT INTO sessions({', '.join(COLS_SESION)}) VALUES ({', '.join('?' * len(COLS_SESION))}) "
                 "ON CONFLICT(provider, session_id) DO UPDATE SET "
                 "account = COALESCE(excluded.account, account), project = COALESCE(project, excluded.project), "
                 "kind = COALESCE(excluded.kind, kind), role = COALESCE(excluded.role, role), "
                 "cli_version = COALESCE(excluded.cli_version, cli_version), first_model = COALESCE(first_model, excluded.first_model), "
                 "started_ts = MIN(COALESCE(started_ts, excluded.started_ts), COALESCE(excluded.started_ts, started_ts)), "
                 "last_ts = MAX(COALESCE(last_ts, excluded.last_ts), COALESCE(excluded.last_ts, last_ts)), "
                 "final_state = COALESCE(excluded.final_state, final_state)")
UPSERT_RELACION = ("INSERT INTO relations(provider, child_session_id, parent_provider, parent_session_id, origin, confidence, "
                   "first_seen, last_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(provider, child_session_id, origin) DO UPDATE SET "
                   "parent_provider = excluded.parent_provider, parent_session_id = excluded.parent_session_id, "
                   "confidence = excluded.confidence, last_seen = excluded.last_seen")
UPSERT_CURSOR = ("INSERT INTO cursors(source_key, dev, ino, size, offset, head_sha, updated_ts) VALUES (?, ?, ?, ?, ?, ?, ?) "
                 "ON CONFLICT(source_key) DO UPDATE SET dev = excluded.dev, ino = excluded.ino, size = excluded.size, "
                 "offset = excluded.offset, head_sha = excluded.head_sha, updated_ts = excluded.updated_ts")
RANGO_CONFIANZA = {"high": 2, "medium": 1, "low": 0}
KIND_DE_ENTRY = {"claude-desktop": "desktop", "cli": "interactive", "sdk-cli": "headless"}


def sentencias(sql):
    """Las sentencias de un script SQL, una por una: executescript confirmaría la transacción de la migración."""
    pendiente = ""
    for linea in sql.splitlines(keepends=True):
        pendiente += linea
        if sqlite3.complete_statement(pendiente):
            yield pendiente.strip()
            pendiente = ""
    if pendiente.strip():
        yield pendiente.strip()


class Historial:
    """El almacén: historial.sqlite3 en ESTADO. Escribe solo quien tiene el candado (historial.lock), y el panel lo toma por una vuelta,
    no por su vida: guardar y podar lo toman un momento si no lo tienen; los demás leen."""

    def __init__(self, dias=HISTORIAL_DIAS, compactar=True):
        self.dias, self.compactar = dias, compactar  # compactar: la purga puede hacer VACUUM (el panel no: congelaría el refresco)
        self.con, self.modo, self.aviso, self._candado, self._purga_en = None, None, "", None, 0.0
        self._archivo = None   # (dev, ino) del archivo que se abrió: si la ruta pasa a ser otro, la conexión ya no es el historial
        self.compacto = True   # el último podar(compactar=True) logró compactar y truncar el -wal

    @property
    def ruta(self):
        return ESTADO / "historial.sqlite3"

    def abrir(self, crear=True, purgar=True, escribe=True):
        """Abre (y con crear, crea) la base; la migra a la versión de este jAIv y aplica la retención. modo queda "rw", o "ro" si es de
        un jAIv más nuevo o su migración falló (con el motivo en aviso), o None si no hay base o no hay sqlite3. Con escribe=False solo
        lee: no crea, no migra, no repara permisos ni purga (modo "ro"), y no deja archivos nuevos en la carpeta."""
        self._cerrar_con()
        self.modo, self.aviso = None, ""
        if sqlite3 is None:
            self.aviso = t("hist.sin_sqlite")
            return
        if not self.ruta.exists() and (not crear or not escribe):
            return
        if not escribe:
            self._solo_lectura("")
            version = self.con.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRACIONES):
                self.aviso = t("hist.version_nueva", v=version)
            return
        asegurar_estado()
        os.close(os.open(self.ruta, os.O_RDWR | os.O_CREAT, 0o600))
        os.chmod(self.ruta, 0o600)  # -wal y -shm nacen con los permisos del archivo principal
        st = self.ruta.stat()
        self._archivo = (st.st_dev, st.st_ino)
        self.con = sqlite3.connect(str(self.ruta), timeout=BUSY_MS / 1000, isolation_level=None)
        self.con.execute(f"PRAGMA busy_timeout = {BUSY_MS}")
        version = self.con.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRACIONES):  # la escribió un jAIv más nuevo: ni se migra ni se toca
            self._solo_lectura(t("hist.version_nueva", v=version))
            return
        if self.con.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
            self.con.execute("PRAGMA journal_mode = WAL")
        self.con.execute("PRAGMA synchronous = NORMAL")
        self.con.execute("PRAGMA foreign_keys = ON")
        self.modo = "rw"
        if version < len(MIGRACIONES):
            with self._con_candado() as libre:  # migra solo quien tiene el candado; si está ocupado, lo hará quien lo tenga
                if libre:
                    self._migrar()
        if purgar and self.modo == "rw":
            self._purgar()

    def cambio_de_archivo(self):
        """La ruta ya no es el archivo que se abrió (lo borró --borrar --todo o lo renombró --reconstruir): hay que reabrir."""
        try:
            st = self.ruta.stat()
        except OSError:
            return True
        return self._archivo is not None and (st.st_dev, st.st_ino) != self._archivo

    def _solo_lectura(self, aviso):
        if self.con:
            self.con.close()
        self.con = sqlite3.connect(f"{self.ruta.as_uri()}?mode=ro", uri=True, isolation_level=None)
        self.con.execute(f"PRAGMA busy_timeout = {BUSY_MS}")
        self.modo, self.aviso = "ro", aviso

    def _migrar(self):
        """Las migraciones que faltan, en una sola transacción. Si falla no se borra nada: queda en solo lectura y se avisa."""
        try:
            self.con.execute("BEGIN IMMEDIATE")
            version = self.con.execute("PRAGMA user_version").fetchone()[0]  # otro jAIv pudo migrar mientras se esperaba el candado
            for n, sql in enumerate(MIGRACIONES[version:], version + 1):
                for sentencia in sentencias(sql):
                    self.con.execute(sentencia)
                self.con.execute(f"PRAGMA user_version = {n}")
            self.con.execute("COMMIT")
        except sqlite3.Error as error:
            self._deshacer()
            self._solo_lectura(t("hist.migracion_fallo", error=error))

    def _deshacer(self):
        try:
            self.con.execute("ROLLBACK")
        except sqlite3.Error:
            pass

    def _purgar(self):
        """La retención: al abrir y, con el panel abierto, cada PURGA_CADA_S (purgar_si_toca); como mucho una vez al día entre todos los
        jAIv. Si la base está ocupada se intenta en la siguiente vuelta."""
        ahora = time.time()
        try:
            ultima = self.con.execute("SELECT updated_ts FROM cursors WHERE source_key = 'purga'").fetchone()
            if ultima and ahora - ultima[0] < PURGA_CADA_S:
                self._purga_en = ultima[0]
                return
            with self._con_candado() as libre:
                if not libre or self.podar(ahora - self.dias * DIA_S, None if self.compactar else False) is None:
                    return
                self.con.execute("INSERT INTO cursors(source_key, updated_ts) VALUES ('purga', ?) "
                                 "ON CONFLICT(source_key) DO UPDATE SET updated_ts = excluded.updated_ts", (ahora,))
            self._purga_en = ahora
        except sqlite3.OperationalError:
            pass

    def purgar_si_toca(self):
        """Lo que el panel llama en cada vuelta: la retención si ya pasó PURGA_CADA_S desde la última, sin compactar el archivo."""
        if self.modo == "rw" and time.time() - self._purga_en >= PURGA_CADA_S:
            self._purgar()

    def podar(self, corte, compactar=None):
        """Borra lo anterior a `corte` (eventos, lecturas del plan, las sesiones que se quedan sin eventos y las relaciones viejas de
        sesiones que ya no están). compactar: True siempre (y borra con secure_delete: lo borrado no queda en el archivo ni en el -wal),
        False nunca, None si fue más de PURGA_VACUUM de los eventos. Devuelve cuántos eventos borró, o None si otro jAIv tiene el candado."""
        with self._con_candado() as libre:
            if not libre:
                return None
            if compactar:
                self.con.execute("PRAGMA secure_delete = ON")
            self.con.execute("BEGIN IMMEDIATE")
            try:
                total = self.con.execute("SELECT count(*) FROM events").fetchone()[0]
                borrados = self.con.execute("DELETE FROM events WHERE ts < ?", (corte,)).rowcount
                self.con.execute("DELETE FROM usage_limits WHERE ts < ?", (corte,))
                self.con.execute("DELETE FROM sessions WHERE NOT EXISTS (SELECT 1 FROM events e "
                                 "WHERE e.provider = sessions.provider AND e.session_id = sessions.session_id)")
                self.con.execute("DELETE FROM relations WHERE last_seen < ? AND NOT EXISTS (SELECT 1 FROM sessions s "
                                 "WHERE s.provider = relations.provider AND s.session_id = relations.child_session_id)", (corte,))
                self.con.execute("COMMIT")
            except sqlite3.Error:
                self._deshacer()
                raise
            if compactar or compactar is None and total and borrados / total > PURGA_VACUUM:
                self.compacto = False
                try:
                    self.con.execute("VACUUM")
                    self.compacto = self.con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0  # 1: alguien lee y no se truncó
                except sqlite3.OperationalError:  # alguien lee justo ahora: se compactará otro día
                    pass
            return borrados

    def guardar(self, eventos, sesiones=(), limites=(), relaciones=(), cursor=None):
        """Todo en una transacción (o entra todo o nada), también el cursor del tramo leído. False si la base es de solo lectura o
        está ocupada (otro tiene el candado o la escritura): esa vuelta se salta y quien llama conserva lo que no se guardó."""
        if self.modo != "rw":
            return False
        ahora = time.time()
        with self._con_candado() as libre:
            if not libre:
                return False
            try:
                self.con.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError:
                return False
            try:
                self.con.executemany(UPSERT_EVENTO, [(e.event_id, e.ts, e.provider, e.account, e.session_id, e.event_type, e.tool, e.call_id,
                                                      e.status, e.category, e.model, e.tok_in, e.tok_cache_read, e.tok_cache_write,
                                                      e.tok_out, e.ctx, e.dur_ms) for e in eventos])
                self.con.executemany(UPSERT_SESION, [tuple(s.get(c) for c in COLS_SESION) for s in sesiones])
                self.con.executemany(f"INSERT INTO usage_limits({', '.join(COLS_LIMITE)}) VALUES ({', '.join('?' * len(COLS_LIMITE))}) "
                                     "ON CONFLICT DO NOTHING", [tuple(x.get(c) for c in COLS_LIMITE) for x in limites])
                self.con.executemany(UPSERT_RELACION, [(r.provider, r.child_session_id, r.parent_provider, r.parent_session_id, r.origin,
                                                        r.confidence, ahora, ahora) for r in relaciones])
                if cursor:
                    self.con.execute(UPSERT_CURSOR, cursor)
                if eventos:  # de aquí sale la «última ingesta» de doctor
                    self.con.execute("INSERT INTO cursors(source_key, updated_ts) VALUES ('ingesta', ?) "
                                     "ON CONFLICT(source_key) DO UPDATE SET updated_ts = excluded.updated_ts", (ahora,))
                self.con.execute("COMMIT")
            except sqlite3.Error:
                self._deshacer()
                raise
            return True

    def cuenta_guardada(self, proveedor, sesion):
        """La cuenta que la base ya conoce de una sesión (None si no hay fila o no se sabía)."""
        fila = self.con.execute("SELECT account FROM sessions WHERE provider = ? AND session_id = ?", (proveedor, sesion)).fetchone()
        return fila[0] if fila else None

    def completar_herramientas(self, proveedor, sesion):
        """Un tool_result que se guardó sin saber su herramienta (su llamada quedó en una pasada anterior, que no se vuelve a leer) la toma
        de su tool_call. Idempotente."""
        pareja = ("SELECT {c} FROM events c WHERE c.provider = events.provider AND c.session_id = events.session_id "
                  "AND c.event_type = 'tool_call' AND c.call_id = events.call_id")
        with self._con_candado() as libre:
            if libre and self.modo == "rw":
                self.con.execute(f"UPDATE events SET tool = ({pareja.format(c='c.tool')}), category = ({pareja.format(c='c.category')}) "
                                 f"WHERE provider = ? AND session_id = ? AND event_type = 'tool_result' AND tool IS NULL AND call_id IS NOT NULL "
                                 f"AND EXISTS ({pareja.format(c='1')})", (proveedor, sesion))

    def tomar_candado(self):
        """Escribe solo quien lo tiene: flock no bloqueante sobre historial.lock. Ya tenerlo cuenta como tomarlo."""
        if self._candado:
            return True
        asegurar_estado()
        f = abrir_estado(ESTADO / "historial.lock", "a")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self._candado = f
        return True

    def soltar_candado(self):
        if self._candado:
            self._candado.close()  # cerrar el archivo suelta el flock
            self._candado = None

    @contextlib.contextmanager
    def _con_candado(self):
        """El candado durante un bloque: si ya se tenía, se conserva; si no, se toma y se suelta al salir. Entrega si se tiene."""
        propio = not self._candado
        tomado = self.tomar_candado()
        try:
            yield tomado
        finally:
            if propio and tomado:
                self.soltar_candado()

    def _cerrar_con(self):
        if self.con:
            if self.modo == "rw":
                try:  # la última conexión que sale deja la carpeta limpia: sin -wal ni -shm (si hay otras abiertas, no pasa nada)
                    self.con.execute("PRAGMA busy_timeout = 0")
                    self.con.execute("PRAGMA journal_mode = DELETE")
                except sqlite3.Error:
                    pass
            self.con.close()
            self.con = None

    def cerrar(self):
        self.soltar_candado()
        self._cerrar_con()

    def tamano(self):
        """Bytes que ocupan la base y sus archivos -wal y -shm."""
        return sum(p.stat().st_size for p in (self.ruta, *(self.ruta.with_name(self.ruta.name + s) for s in ("-wal", "-shm"))) if p.exists())


def tam_txt(n):
    return f"{n} B" if n < 1024 else f"{n / 1024:.1f} KB" if n < 1048576 else f"{n / 1048576:.1f} MB"


def hace_txt(seg):
    return t("doc.historial_hace", x=dur(seg))


def resumen_doctor(conf):
    """La línea de doctor: ruta, tamaño, esquema, retención, permisos y última ingesta; o por qué no hay historial. Solo lee: unos
    permisos que no son 0600 (archivo) y 0700 (carpeta) se avisan, no se reparan; los repara quien escribe."""
    if sqlite3 is None:
        return t("doc.historial_sin_sqlite")
    if not conf["activo"]:
        return t("doc.historial_apagado")
    h = Historial(conf["dias"])
    try:
        h.abrir(crear=False, purgar=False, escribe=False)
        if h.con is None:
            return t("doc.historial_vacio", ruta=corta_home(h.ruta))
        if h.aviso:
            return f"⚠ {h.aviso}"
        ultima = h.con.execute("SELECT updated_ts FROM cursors WHERE source_key = 'ingesta'").fetchone()
        archivo, carpeta = h.ruta.stat().st_mode & 0o777, ESTADO.stat().st_mode & 0o777
        linea = t("doc.historial_ok", ruta=corta_home(h.ruta), tam=tam_txt(h.tamano()), v=h.con.execute("PRAGMA user_version").fetchone()[0],
                  dias=conf["dias"], ingesta=hace_txt(time.time() - ultima[0]) if ultima else t("doc.historial_sin_ingesta"),
                  perm=f"{archivo:o}/{carpeta:o}")
        return linea if (archivo, carpeta) == (0o600, 0o700) else "⚠" + linea.removeprefix("✓") + t("doc.historial_perm_mal")
    except sqlite3.Error as error:
        return t("doc.historial_error", error=error)
    finally:
        h.cerrar()


# ── de los seguidores a las filas ──

def sid_de(seguidor):
    """Cómo se llama la sesión en el panel y el JSON: un subagente, sin el «agent-» de su archivo."""
    return seguidor.ruta.stem.removeprefix("agent-")


def normalizar(seguidor, eventos, cuenta):
    """Los eventos de un seguidor con el nombre de sesión de arriba y la cuenta dicha."""
    sid = sid_de(seguidor)
    return [replace(e, session_id=sid, account=cuenta) for e in eventos]


def rol_de(seguidor, roles):
    """El rol de una sesión: el de padres.tsv (roles: hijo → rol) o, en un subagente, el agentType de su .meta.json."""
    ruta = seguidor.ruta
    if es_subagente_ruta(ruta):
        try:
            meta = json.loads(ruta.with_name(ruta.name.replace(".jsonl", ".meta.json")).read_text())
            tipo = meta.get("agentType")
        except (OSError, ValueError, AttributeError):
            return None
        return tipo if isinstance(tipo, str) else None
    return roles.get(sid_de(seguidor))


def es_subagente_ruta(ruta):
    return ruta.parent.name == "subagents"


def fila_sesion(seguidor, cuenta, rol, eventos):
    """La fila de sessions de lo que el seguidor sabe de su sesión y de los eventos que acaba de entregar. Al guardarla, lo que la
    base ya sabía (proyecto y primer modelo, el primero que llegó; las horas, el mínimo y el máximo) no se pisa."""
    respuestas = sorted((e for e in eventos if e.event_type == "response" and e.model), key=lambda e: e.ts)
    finales = sorted((e for e in eventos if e.event_type == "final_state" and e.status), key=lambda e: e.ts)
    return {"provider": seguidor.proveedor, "session_id": sid_de(seguidor), "account": cuenta, "project": seguidor.cwd_inicial or None,
            "kind": "subagent" if es_subagente_ruta(seguidor.ruta) else KIND_DE_ENTRY.get(seguidor.entry),
            "role": rol, "cli_version": seguidor.version or None, "first_model": respuestas[0].model if respuestas else None,
            "started_ts": min(e.ts for e in eventos), "last_ts": max(e.ts for e in eventos),
            "final_state": finales[-1].status if finales else None}


def limites_nuevos(datos, vistos):
    """Las lecturas de /usage que aún no se guardaron: una fila por cuenta, ventana y hora de lectura. `vistos` (cuenta → hora de su
    última lectura guardada) lo actualiza quien confirma que se guardaron."""
    filas = []
    for cuenta, d in datos.items():
        if vistos.get(cuenta) != d["ts"]:
            filas += [{"ts": d["ts"], "provider": Seguidor.proveedor, "account": cuenta, "window": etiqueta, "used_pct": float(pct),
                       "resets_at": reinicio_epoch(reinicio, d["ts"])} for etiqueta, pct, reinicio in d["limites"]]
    return filas


# ── indexar: el backfill con cursores ──

def huella(ruta, n):
    with ruta.open("rb") as f:
        return hashlib.sha256(f.read(n)).hexdigest()


def desde_donde(con, clave, ruta, st):
    """Dónde seguir leyendo un archivo según su cursor: 0 si no se conocía, se reemplazó o se truncó (se relee entero; la idempotencia
    evita duplicados), el offset donde quedó si creció, y None si no cambió."""
    fila = con.execute("SELECT dev, ino, size, offset, head_sha FROM cursors WHERE source_key = ?", (clave,)).fetchone()
    if not fila or fila[4] is None:
        return 0
    dev, ino, tam, offset, head = fila
    if (dev, ino) != (st.st_dev, st.st_ino) or st.st_size < tam or huella(ruta, min(HEAD_B, tam)) != head:
        return 0
    return None if st.st_size == tam else offset


def guardar_lote(h, s, cuenta, roles, eventos, cursor):
    """Guarda lo juntado de un transcript (sus eventos, su fila de sesión y el cursor de hasta dónde se leyó) en una sola transacción.
    Devuelve (si se guardó, las filas de sesión)."""
    sesion = [fila_sesion(s, cuenta, rol_de(s, roles), eventos)] if eventos else []
    return h.guardar(sorted(eventos, key=lambda e: e.event_id), sesiones=sesion, cursor=cursor), sesion


def indexar(h, conf):
    """Recorre todos los transcripts de las cuentas, solo en lectura, y guarda lo que su cursor dice que falta. Devuelve
    {"archivos", "sesiones", "eventos", "perdidos"}, o None si la base estaba ocupada."""
    fuente = FuenteClaude()
    resultado = {"archivos": 0, "sesiones": 0, "eventos": 0, "perdidos": 0}
    if not fuente.disponible():
        return resultado
    mapa, filas = cuentas(conf["cuentas"]), filas_registro()
    quien = Identidad("", conf["cuentas"], filas)
    roles = {hijo: rol for _, _, hijo, rol, *_ in filas if rol != "reply"}
    refs = fuente.descubrir(0)
    antes_n = h.con.execute("SELECT count(*) FROM events").fetchone()[0]
    con_cuenta, sesiones = {}, set()
    for ref in sorted(refs, key=lambda r: (es_subagente(r), r.locator)):  # primero las sesiones: un subagente es de la cuenta de su padre
        ruta = Path(ref.locator)
        try:
            st = ruta.stat()
        except OSError:
            continue
        clave = f"{ref.provider}|{ref.locator}"
        inicio = desde_donde(h.con, clave, ruta, st)
        if inicio is None:
            continue
        s = fuente.seguidor(ref)
        s.prefiltrar, s.eventos_max = PREFILTRAR, float("inf")  # se drena cada TRAMO_B: la cola del panel (EVENTOS_MAX) no aplica
        previa = None
        if inicio:
            s.retomar(inicio)
            previa = h.cuenta_guardada(s.proveedor, sid_de(s))  # el seguidor ya no ve el session-owner: lo que se supo, se conserva
        resultado["archivos"] += 1
        juntos, cuenta, cursor = [], None, None
        while True:
            antes = s.offset
            s.actualizar(mapa, TRAMO_B)
            if s.offset != antes:
                # la cuenta que el panel mostraría: sin dueño conocido queda sin cuenta, no se adivina por la carpeta donde está el archivo
                cuenta = (con_cuenta.get(ruta.parent.parent.name) if es_subagente(ref) else None) or previa \
                    or quien.de(sid_de(s), s).rstrip("?") or None
                con_cuenta[sid_de(s)] = cuenta
                juntos += normalizar(s, s.drenar_eventos(), cuenta)
                cursor = (clave, st.st_dev, st.st_ino, s.offset, s.offset - len(s.resto), huella(ruta, min(HEAD_B, s.offset)), time.time())
            if cursor and (s.offset == antes or len(juntos) >= LOTE_EVENTOS):
                guardado, sesion = guardar_lote(h, s, cuenta, roles, juntos, cursor)
                if not guardado:
                    return None
                sesiones |= {x["session_id"] for x in sesion}
                juntos, cursor = [], None
            if s.offset == antes:
                break
        if inicio:
            h.completar_herramientas(s.proveedor, sid_de(s))
        resultado["perdidos"] += s.eventos_perdidos
    if not h.guardar([], relaciones=fuente.relaciones(refs)):
        return None
    resultado["sesiones"] = len(sesiones)
    resultado["eventos"] = h.con.execute("SELECT count(*) FROM events").fetchone()[0] - antes_n  # únicos: una respuesta partida entre tramos cuenta una vez
    return resultado


# ── consultas ──

def fecha_local(texto_):
    """AAAA-MM-DD → medianoche local en epoch; ValueError si no es esa forma."""
    return time.mktime(datetime.strptime(texto_, "%Y-%m-%d").timetuple())


def pct(x):
    return None if x is None else round(x, 1)


def lista_sesiones(con, desde, proyecto, proveedor, cuenta):
    donde, args = [], []
    if desde is not None:
        donde.append("s.started_ts >= ?")
        args.append(desde)
    if proyecto:
        donde.append("(s.project = ? OR s.project LIKE ? ESCAPE '\\')")
        args += [proyecto.rstrip("/"), proyecto.rstrip("/").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"]
    if proveedor:
        donde.append("s.provider = ?")
        args.append(proveedor)
    if cuenta:
        donde.append("s.account = ?")
        args.append(cuenta)
    suma = lambda col: f"COALESCE(SUM(CASE WHEN e.event_type = 'response' THEN e.{col} END), 0)"
    filas = con.execute(
        f"SELECT s.provider, s.session_id, s.account, s.project, s.kind, s.role, s.first_model, s.started_ts, s.last_ts, s.final_state, "
        f"{suma('tok_in')}, {suma('tok_cache_read')}, {suma('tok_cache_write')}, {suma('tok_out')}, "
        "COUNT(CASE WHEN e.event_type = 'tool_call' THEN 1 END), "
        "COUNT(CASE WHEN e.event_type = 'tool_result' AND e.status IN ('error', 'denied') THEN 1 END) "
        "FROM sessions s LEFT JOIN events e ON e.provider = s.provider AND e.session_id = s.session_id "
        + (f"WHERE {' AND '.join(donde)} " if donde else "") + "GROUP BY s.provider, s.session_id ORDER BY s.started_ts DESC, s.session_id",
        args).fetchall()
    return [{"proveedor": p, "sesion": sid, "cuenta": cta, "proyecto": proy, "tipo": tipo, "rol": rol, "modelo": modelo, "inicio": ini,
             "duracion_s": fin - ini if ini is not None and fin is not None else None,
             "tokens": {"in": ti, "cache_leida": cl, "cache_escrita": ce, "out": to}, "herramientas": herr, "fallos": fallos,
             "estado_final": final}
            for p, sid, cta, proy, tipo, rol, modelo, ini, fin, final, ti, cl, ce, to, herr, fallos in filas]


def comparar(con, por, dias):
    """Las sesiones de los últimos `dias` días, agrupadas por modelo, rol o proveedor."""
    columna = {"modelo": "first_model", "rol": "role", "proveedor": "provider"}[por]
    suma = lambda col: f"COALESCE(SUM(CASE WHEN e.event_type = 'response' THEN e.{col} END), 0)"
    filas = con.execute(
        f"SELECT s.{columna}, s.final_state, s.started_ts, s.last_ts, {suma('tok_in')}, {suma('tok_cache_read')}, {suma('tok_cache_write')}, "
        f"{suma('tok_out')}, COUNT(CASE WHEN e.event_type = 'tool_result' THEN 1 END), "
        "COUNT(CASE WHEN e.event_type = 'tool_result' AND e.status IN ('error', 'denied') THEN 1 END) "
        "FROM sessions s LEFT JOIN events e ON e.provider = s.provider AND e.session_id = s.session_id "
        "WHERE s.started_ts >= ? GROUP BY s.provider, s.session_id", (time.time() - dias * DIA_S,)).fetchall()
    grupos = {}
    for grupo, final, ini, fin, ti, cl, ce, to, resultados, fallos in filas:
        g = grupos.setdefault(grupo, {"grupo": grupo, "sesiones": 0, "tok": 0, "dur": 0.0, "con_dur": 0, "cl": 0, "ce": 0,
                                      "resultados": 0, "fallos": 0, "con_estado": 0, "terminadas": 0, "bloqueadas": 0})
        g["sesiones"] += 1
        g["tok"] += ti + cl + ce + to
        g["cl"], g["ce"] = g["cl"] + cl, g["ce"] + ce
        g["resultados"], g["fallos"] = g["resultados"] + resultados, g["fallos"] + fallos
        if ini is not None and fin is not None:
            g["dur"], g["con_dur"] = g["dur"] + fin - ini, g["con_dur"] + 1
        if final:
            g["con_estado"] += 1
            g["terminadas"] += final == "terminado"
            g["bloqueadas"] += final == "bloqueado"
    razon = lambda a, b: a / b if b else None
    return sorted(({"grupo": g["grupo"], "sesiones": g["sesiones"], "tokens_por_sesion": g["tok"] / g["sesiones"],
                    "duracion_media_s": razon(g["dur"], g["con_dur"]), "tasa_fallos": razon(g["fallos"], g["resultados"]),
                    "terminadas_pct": None if not g["con_estado"] else 100 * g["terminadas"] / g["con_estado"],
                    "bloqueadas_pct": None if not g["con_estado"] else 100 * g["bloqueadas"] / g["con_estado"],
                    "ratio_cache": razon(g["cl"], g["cl"] + g["ce"])} for g in grupos.values()),
                  key=lambda r: (-r["sesiones"], str(r["grupo"])))


def uso_del_plan(con, desde, proveedor, cuenta):
    donde, args = [], []
    for col, valor in (("ts >=", desde), ("provider =", proveedor), ("account =", cuenta)):
        if valor is not None:
            donde.append(f"{col} ?")
            args.append(valor)
    filas = con.execute("SELECT provider, account, window, ts, used_pct FROM usage_limits "
                        + (f"WHERE {' AND '.join(donde)} " if donde else "") + "ORDER BY provider, account, window, ts", args).fetchall()
    grupos = {}
    for p, cta, ventana, ts, usado in filas:
        g = grupos.setdefault((p, cta, ventana), {"proveedor": p, "cuenta": cta, "ventana": ventana, "lecturas": 0, "ultima_pct": None,
                                                  "maximo_pct": None, "ultima_ts": None})
        g["lecturas"] += 1
        g["ultima_pct"], g["ultima_ts"] = usado, ts
        if usado is not None and (g["maximo_pct"] is None or usado > g["maximo_pct"]):
            g["maximo_pct"] = usado
    return list(grupos.values())


def arbol_de(con, prefijo):
    """El árbol de delegación de la sesión que empieza por `prefijo`: sube por la relación más segura de cada hijo hasta la raíz y de
    ahí baja con el origen y la confianza de cada arista. (None, motivo) si no hay una sesión que lo cumpla."""
    filas = con.execute("SELECT provider, child_session_id, parent_provider, parent_session_id, origin, confidence, last_seen "
                        "FROM relations").fetchall()
    conocidas = {}
    for p, sid in con.execute("SELECT provider, session_id FROM sessions").fetchall():
        conocidas.setdefault(sid, p)
    for p, hijo, pp, padre, *_ in filas:
        conocidas.setdefault(hijo, p)
        conocidas.setdefault(padre, pp)
    candidatas = [sid for sid in conocidas if sid.startswith(prefijo)]
    if prefijo in conocidas:
        candidatas = [prefijo]
    if not candidatas:
        return None, t("hist.arbol_no", x=prefijo)
    if len(candidatas) > 1:
        return None, t("hist.arbol_ambiguo", x=prefijo, n=len(candidatas))
    mejor, hijos = {}, {}  # (proveedor, hijo) → su relación más segura
    for fila in filas:
        clave = (fila[0], fila[1])
        if clave not in mejor or (RANGO_CONFIANZA[fila[5]], fila[6] or 0) > (RANGO_CONFIANZA[mejor[clave][5]], mejor[clave][6] or 0):
            mejor[clave] = fila
    for fila in mejor.values():
        hijos.setdefault((fila[2], fila[3]), []).append(fila)
    actual, vistos = (conocidas[candidatas[0]], candidatas[0]), set()
    while actual in mejor and actual not in vistos:
        vistos.add(actual)
        actual = (mejor[actual][2], mejor[actual][3])

    def nodo(clave, fila, camino):
        return {"proveedor": clave[0], "sesion": clave[1], "origen": fila[4] if fila else None, "confianza": fila[5] if fila else None,
                "hijos": [nodo((f[0], f[1]), f, camino | {clave}) for f in sorted(hijos.get(clave, ()), key=lambda f: f[1])
                          if (f[0], f[1]) not in camino]}
    return nodo(actual, None, frozenset()), ""


def lineas_arbol(nodo, nivel=0):
    marca = "≈ " if nodo["confianza"] in ("medium", "low") else ""
    arista = f"  {nodo['origen']} · {nodo['confianza']}" if nodo["origen"] else ""
    yield f"{'  ' * nivel}{marca}{nodo['sesion']}  [{nodo['proveedor']}]{arista}"
    for hijo in nodo["hijos"]:
        yield from lineas_arbol(hijo, nivel + 1)


def tabla(encabezados, filas):
    """Texto en columnas: la primera fila son los encabezados."""
    todas = [encabezados, *filas]
    anchos = [max(len(str(f[i])) for f in todas) for i in range(len(encabezados))]
    return "\n".join("  ".join(str(x).ljust(a) for x, a in zip(f, anchos)).rstrip() for f in todas)


def hora_txt(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts is not None else "-"


def texto_sesiones(filas):
    return tabla([t("hist.col_sesion"), t("hist.col_inicio"), t("hist.col_dur"), t("hist.col_cuenta"), t("hist.col_modelo"),
                  t("hist.col_tokens"), t("hist.col_herram"), t("hist.col_fallos"), t("hist.col_estado"), t("hist.col_proyecto")],
                 [(f["sesion"][:8], hora_txt(f["inicio"]), dur(f["duracion_s"]) if f["duracion_s"] is not None else "-", f["cuenta"] or "-",
                   (f["modelo"] or "-").removeprefix("claude-"), miles(sum(f["tokens"].values())), f["herramientas"], f["fallos"],
                   f["estado_final"] or "-", f["proyecto"] or "-") for f in filas])


def texto_comparacion(filas):
    p = lambda x: "-" if x is None else f"{x:.1f}"
    return tabla([t("hist.col_grupo"), t("hist.col_sesiones"), t("hist.col_tok_sesion"), t("hist.col_dur_media"), t("hist.col_tasa_fallos"),
                  t("hist.col_terminadas"), t("hist.col_bloqueadas"), t("hist.col_cache")],
                 [(f["grupo"] or "-", f["sesiones"], miles(int(f["tokens_por_sesion"])),
                   dur(f["duracion_media_s"]) if f["duracion_media_s"] is not None else "-",
                   p(None if f["tasa_fallos"] is None else 100 * f["tasa_fallos"]), p(f["terminadas_pct"]), p(f["bloqueadas_pct"]),
                   p(None if f["ratio_cache"] is None else 100 * f["ratio_cache"])) for f in filas])


def texto_uso(filas):
    p = lambda x: "-" if x is None else f"{x:.0f}"
    return tabla([t("hist.col_proveedor"), t("hist.col_cuenta"), t("hist.col_ventana"), t("hist.col_lecturas"), t("hist.col_ultima"),
                  t("hist.col_maximo"), t("hist.col_hora")],
                 [(f["proveedor"], f["cuenta"], f["ventana"], f["lecturas"], p(f["ultima_pct"]), p(f["maximo_pct"]), hora_txt(f["ultima_ts"]))
                  for f in filas])


# ── el subcomando ──

CON_VALOR = ("--desde", "--proyecto", "--proveedor", "--cuenta", "--comparar", "--dias", "--arbol", "--antes")
SIN_VALOR = ("--uso", "--indexar", "--reconstruir", "--borrar", "--todo", "--json")
ACCIONES = ("--comparar", "--arbol", "--uso", "--indexar", "--reconstruir", "--borrar")


def opciones(argv):
    """argv → {bandera: valor} (True en las que no llevan valor); ValueError con el motivo si no se entiende."""
    o, resto = {}, list(argv)
    while resto:
        a = resto.pop(0)
        if a in SIN_VALOR:
            o[a] = True
        elif a in CON_VALOR and resto:
            o[a] = resto.pop(0)
        else:
            raise ValueError(t("hist.opcion", x=a))
    if sum(a in o for a in ACCIONES) > 1:
        raise ValueError(t("hist.una_accion"))
    if "--comparar" in o and o["--comparar"] not in ("modelo", "rol", "proveedor"):
        raise ValueError(t("hist.comparar_mal", x=o["--comparar"]))
    if "--dias" in o and ("--comparar" not in o or not o["--dias"].isdigit() or int(o["--dias"]) < 1):
        raise ValueError(t("hist.dias_mal"))
    if "--borrar" in o and ("--antes" in o) == ("--todo" in o):
        raise ValueError(t("hist.borrar_mal"))
    for k in ("--desde", "--antes"):
        if k in o:
            try:
                o[k] = fecha_local(o[k])
            except ValueError:
                raise ValueError(t("hist.fecha_mala", x=o[k])) from None
    return o


def salida(o, datos, texto_):
    print(json.dumps(datos, ensure_ascii=False) if "--json" in o else texto_)


def borrar(o, h):
    if "--todo" in o:
        h._cerrar_con()  # el candado se suelta después de borrar: un panel que reabre no escribe en lo que se va
        nombres = [h.ruta.name + s for s in ("", "-wal", "-shm")]
        nombres += [n + ".old" + s for n in [h.ruta.name] for s in ("", "-wal", "-shm")]  # lo que dejó --reconstruir también es historial
        borrados = [p for p in (h.ruta.with_name(n) for n in nombres) if p.exists()]
        for p in borrados:
            p.unlink()
        salida(o, {"borrados": [p.name for p in borrados]}, t("hist.borrado_todo", n=len(borrados)) if borrados else t("hist.nada_que_borrar"))
        return 0
    n = h.podar(o["--antes"], compactar=True)  # lo borrado no puede quedar en páginas libres
    if not h.compacto:
        print(t("hist.no_compacto"), file=sys.stderr)
    salida(o, {"eventos": n}, t("hist.borrado", n=n))
    return 0


def reconstruir(o, h, conf):
    """Renombra la base (y su -wal y -shm) a .old, reindexa todo desde los transcripts y dice cuántas sesiones del .old ya no tienen
    transcript: esas solo viven en el .old. Con el candado ya tomado."""
    ruta = h.ruta
    viejo = ruta.with_name(ruta.name + ".old")
    if viejo.exists():
        print(t("hist.old_existe", old=viejo), file=sys.stderr)
        return 1
    antes = set()
    if ruta.exists():
        try:
            for modo in ("rw", "ro"):  # la primera pasada vuelca el -wal al archivo; la segunda lee lo que había
                con = sqlite3.connect(str(ruta) if modo == "rw" else f"{ruta.as_uri()}?mode=ro", uri=modo == "ro")
                try:
                    if modo == "rw":
                        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    else:
                        antes = set(con.execute("SELECT provider, session_id FROM sessions").fetchall())
                finally:
                    con.close()
        except sqlite3.Error:
            pass
        h._cerrar_con()
        for sufijo in ("", "-wal", "-shm"):
            origen = ruta.with_name(ruta.name + sufijo)
            if origen.exists():
                os.replace(origen, ruta.with_name(viejo.name + sufijo))
    h.abrir(purgar=False)
    if h.modo != "rw":
        print(h.aviso, file=sys.stderr)
        return 1
    r = indexar(h, conf)
    if r is None:
        print(t("hist.ocupado"), file=sys.stderr)
        return 1
    perdidas = len(antes - set(h.con.execute("SELECT provider, session_id FROM sessions").fetchall()))
    salida(o, {**r, "old": str(viejo) if antes else None, "perdidas": perdidas}, t("hist.reconstruido", **r, old=viejo, perdidas=perdidas))
    return 0


def historial_cmd(argv):
    """jaiv historial: consulta, indexa, reconstruye o borra el almacén de eventos. Salida 0 bien, 1 no se pudo (apagado, ocupado, no
    existe), 2 argumentos mal."""
    try:
        o = opciones(argv)
    except ValueError as error:
        print(f"{error}\n{t('uso.historial')}", file=sys.stderr)
        return 2
    if sqlite3 is None:
        print(t("hist.sin_sqlite"), file=sys.stderr)
        return 1
    cfg = historial_de(leer_config()[0])
    escribe = "--indexar" in o or "--reconstruir" in o
    if escribe and not cfg["activo"]:
        print(t("hist.desactivado"), file=sys.stderr)
        return 1
    h = Historial(cfg["dias"])
    try:
        if escribe or "--borrar" in o:
            if not escribe and not h.ruta.exists():
                print(t("hist.nada_que_borrar"))
                return 0
            if not h.tomar_candado():  # ingiere (y borra) solo quien tiene el candado
                print(t("hist.ocupado"), file=sys.stderr)
                return 1
            if "--reconstruir" in o:
                return reconstruir(o, h, setup())
            if "--todo" in o:
                return borrar(o, h)
            h.abrir(crear=escribe, purgar="--indexar" in o)  # indexar aplica la retención (y puede compactar), como el panel
            if h.modo != "rw":
                print(h.aviso, file=sys.stderr)
                return 1
            if "--borrar" in o:
                return borrar(o, h)
            r = indexar(h, setup())
            if r is None:
                print(t("hist.ocupado"), file=sys.stderr)
                return 1
            salida(o, r, t("hist.indexado", **r))
            return 0
        h.abrir(crear=False, purgar=False, escribe=False)  # leer no escribe: ni crea, ni migra, ni toma el candado
        if h.con is None:
            if "--arbol" in o:
                print(t("hist.arbol_no", x=o["--arbol"]), file=sys.stderr)
                return 1
            salida(o, [], t("hist.vacio"))
            return 0
        if h.aviso and "--json" not in o:
            print(f"⚠ {h.aviso}", file=sys.stderr)
        if "--arbol" in o:
            arbol, motivo = arbol_de(h.con, o["--arbol"])
            if arbol is None:
                print(motivo, file=sys.stderr)
                return 1
            salida(o, arbol, "\n".join(lineas_arbol(arbol)))
        elif "--comparar" in o:
            filas = comparar(h.con, o["--comparar"], int(o.get("--dias", 30)))
            salida(o, filas, texto_comparacion(filas) if filas else t("hist.vacio"))
        elif "--uso" in o:
            filas = uso_del_plan(h.con, o.get("--desde"), o.get("--proveedor"), o.get("--cuenta"))
            salida(o, filas, texto_uso(filas) if filas else t("hist.vacio"))
        else:
            desde = o["--desde"] if "--desde" in o else time.time() - DESDE_DIAS * DIA_S
            filas = lista_sesiones(h.con, desde, o.get("--proyecto"), o.get("--proveedor"), o.get("--cuenta"))
            salida(o, filas, texto_sesiones(filas) if filas else t("hist.vacio"))
        return 0
    except sqlite3.OperationalError:  # alguien escribe y no suelta la base
        print(t("hist.ocupado"), file=sys.stderr)
        return 1
    except sqlite3.Error as error:
        print(t("hist.error", error=error), file=sys.stderr)
        return 1
    finally:
        h.cerrar()
