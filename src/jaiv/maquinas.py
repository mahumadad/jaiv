# jaiv:solo-fuente
# Maquinas: otras máquinas por ssh
import json, os, shlex, signal, subprocess, tempfile, time
from pathlib import Path
from jaiv import MAQUINA_ESPERA_MAX_S, MAQUINA_MAX_S, SNAPSHOT_VERSION
from jaiv.textos import t
from jaiv.config import asegurar_estado, ejecutable
from jaiv.transcripts import limpio
from jaiv.fuentes.claude import Seguidor
from jaiv.estados import GRUPO_COLOR
from jaiv.uso import ESTADO
# jaiv:fin
def ssh_args(host, remoto):
    """El ssh de siempre: sin preguntar nada, con límite para conectar y con la conexión reutilizada un minuto."""
    try:
        asegurar_estado()  # ahí va el socket de ControlPath
    except OSError:
        pass
    return [ejecutable("ssh") or "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ControlMaster=auto",
            "-o", f'ControlPath="{ESTADO}/ssh-%C"', "-o", "ControlPersist=60", host, shlex.join(remoto)]


def sesion_remota(x):
    """Una sesión de `jaiv --json` de otra máquina, con los tipos que jAIv usa; None si no se puede usar."""
    if not isinstance(x, dict):
        return None
    es_num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e18  # sin NaN ni infinitos
    numero = lambda k: x[k] if es_num(x.get(k)) else 0
    texto_ = lambda k, n=200, saltos=False: limpio(x[k], n, saltos) if isinstance(x.get(k), str) else ""
    sid, est = texto_("id", 80), texto_("estado")
    if not sid or not est:
        return None
    return dict(sid=sid, nombre=texto_("nombre"), cwd=texto_("cwd"), rama=texto_("rama", 80), cuenta=texto_("cuenta", 40), tipo=texto_("tipo", 40),
                est=est, grupo=x["grupo"] if isinstance(x.get("grupo"), int) and x["grupo"] in GRUPO_COLOR else 4,
                alarmas=[limpio(a, 40) for a in x["alarmas"] if isinstance(a, str)] if isinstance(x.get("alarmas"), list) else [],
                padre=texto_("padre", 80) or None, worker=x.get("worker") is True, corriendo=x.get("corriendo") is True,
                pregunta=texto_("pregunta", 4000, True) if isinstance(x.get("pregunta"), str) else None,
                final=texto_("final", 4000, True), accion=texto_("accion", 120), modo=texto_("modo", 30), modelo=texto_("modelo", 40) or "?",
                actividad=numero("actividad"), inicio=numero("inicio"), ctx=int(numero("ctx")),
                costo=x["costo"] if es_num(x.get("costo")) else None,
                prs=[n for n in x["prs"] if isinstance(n, int) and not isinstance(n, bool)] if isinstance(x.get("prs"), list) else [])


def leer_snapshot(rc, salida, err):
    """Lo que devolvió `ssh host jaiv --json` → (sesiones, "") o (None, motivo corto de por qué no sirve)."""
    if rc:
        ultima = next((ln.strip() for ln in reversed(err.splitlines()) if ln.strip()), "")
        return None, limpio(ultima, 70) or t("ssh.codigo", rc=rc)
    try:
        d = json.loads(salida)
    except ValueError:
        return None, t("ssh.no_json")
    if not isinstance(d, dict) or not isinstance(d.get("sesiones"), list):
        return None, t("ssh.inesperada")
    if d.get("version") != SNAPSHOT_VERSION:
        return None, t("ssh.version", v=limpio(str(d.get("version")), 10))
    return sorted(filter(None, map(sesion_remota, d["sesiones"])), key=lambda s: (s["inicio"], s["sid"])), ""


def item_remoto(maquina, pos, x):
    """Una sesión de otra máquina como las de Panel.items: el Seguidor no lee ningún transcript, solo guarda lo que llegó."""
    s = Seguidor(Path(maquina) / x["sid"])
    s.mtime, s.cwd, s.rama, s.titulo, s.accion, s.modelo, s.ctx, s.costo, s.inicio, s.prs, s.modo = (
        x["actividad"], x["cwd"], x["rama"], x["nombre"], x["accion"], x["modelo"], x["ctx"], x["costo"], x["inicio"], x["prs"], x["modo"])
    return dict(sid=x["sid"], s=s, cuenta=f"{maquina}/{x['cuenta']}", est=x["est"], grupo=x["grupo"], alarmas=x["alarmas"], tipo=x["tipo"],
                subs=0, desc="", padre=x["padre"], worker=x["worker"], dir="", final=x["final"], nombre=x["nombre"],
                maquina=maquina, pos=pos, corriendo=x["corriendo"], pregunta=x["pregunta"])


def probar_maquina(x):
    """Lo mismo que hace el panel, una vez y esperando: (nº de sesiones, "") o (None, motivo)."""
    try:
        r = subprocess.run(ssh_args(x["ssh"], ["jaiv", "--json"]), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           errors="replace", timeout=MAQUINA_MAX_S)
    except subprocess.TimeoutExpired:
        return None, t("ssh.sin_respuesta", x=MAQUINA_MAX_S)
    except OSError as error:
        return None, t("ssh.no_lanzar", x=error.strerror or error)
    sesiones, motivo = leer_snapshot(r.returncode, r.stdout, r.stderr)
    return (len(sesiones) if sesiones is not None else None), motivo


class Maquinas:
    """Las sesiones de otras máquinas: `ssh <host> jaiv --json` en segundo plano, una lectura por máquina cada cada_s.
    Si falla, la máquina queda con su motivo y se reintenta con espera creciente; mientras, se conserva lo último leído."""

    def __init__(self, conf):
        self.lista, self.estado = [], {}
        self.configurar(conf)

    def configurar(self, conf):
        self.lista = conf["maquinas"]
        for nombre in [n for n in self.estado if n not in {x["nombre"] for x in self.lista}]:
            self._soltar(self.estado.pop(nombre))
        for x in self.lista:
            self.estado.setdefault(x["nombre"], dict(proc=None, t0=0.0, proximo=0.0, fallos=0, motivo="", ts=0.0, items=[]))

    @staticmethod
    def _soltar(e):
        p = e["proc"]
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                p.kill()
        if p:
            p.wait()
        for k in ("salida", "err"):
            if e.get(k):
                e.pop(k).close()
        e["proc"] = None

    def _lanzar(self, x, e, ahora):
        e["salida"], e["err"] = (tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") for _ in range(2))
        try:
            e["proc"] = subprocess.Popen(ssh_args(x["ssh"], ["jaiv", "--json"]), stdin=subprocess.DEVNULL, stdout=e["salida"],
                                         stderr=e["err"], start_new_session=True)
        except OSError as error:
            self._soltar(e)
            self._fallo(x, e, ahora, t("ssh.no_lanzar", x=error.strerror or error))
        else:
            e["t0"] = ahora

    def _fallo(self, x, e, ahora, motivo):
        e["fallos"] += 1
        e["motivo"] = motivo
        e["proximo"] = ahora + min(x["cada_s"] * 2 ** e["fallos"], MAQUINA_ESPERA_MAX_S)

    def tick(self):
        """Recoge lo que terminó, corta lo que tardó de más y lanza lo que toca. Nunca espera."""
        ahora = time.time()
        for x in self.lista:
            e = self.estado[x["nombre"]]
            p = e["proc"]
            if p:
                rc = p.poll()
                if rc is None and ahora - e["t0"] < MAQUINA_MAX_S:
                    continue
                if rc is None:
                    self._soltar(e)
                    self._fallo(x, e, ahora, t("ssh.sin_respuesta", x=MAQUINA_MAX_S))
                else:
                    salida, err = (e[k].seek(0) or e[k].read() for k in ("salida", "err"))
                    self._soltar(e)
                    sesiones, motivo = leer_snapshot(rc, salida, err)
                    if sesiones is None:
                        self._fallo(x, e, ahora, motivo)
                    else:
                        e.update(motivo="", fallos=0, ts=ahora, proximo=ahora + x["cada_s"],
                                 items=[item_remoto(x["nombre"], i, s) for i, s in enumerate(sesiones)])
            if not e["proc"] and ahora >= e["proximo"]:
                self._lanzar(x, e, ahora)

    def esperar(self, max_s=None):
        """Para la captura de una vez (--una): lo que se pueda leer en el tiempo que da cada ssh."""
        fin = time.time() + (MAQUINA_MAX_S + 1 if max_s is None else max_s)
        self.tick()
        while any(e["proc"] for e in self.estado.values()) and time.time() < fin:
            time.sleep(0.05)
            self.tick()

    def refrescar(self, nombre):
        """Que la próxima lectura de esa máquina sea ya (tras responder o detener allí)."""
        if nombre in self.estado:
            self.estado[nombre]["proximo"] = 0.0

    def cerrar(self):
        for e in self.estado.values():
            self._soltar(e)

    def items(self):
        return [it for x in self.lista for it in self.estado[x["nombre"]]["items"]]

    def sids(self, nombre):
        return {it["sid"] for it in self.estado[nombre]["items"]}

    def con_datos(self):
        return {n for n, e in self.estado.items() if e["ts"]}

    def caidas(self):
        """(nombre, motivo, cuándo se leyó por última vez o 0) de las máquinas que no responden, en el orden de la config."""
        return [(x["nombre"], e["motivo"], e["ts"]) for x in self.lista if (e := self.estado[x["nombre"]])["motivo"]]


