# jaiv:solo-fuente
# Uso: /usage por cuenta, historia y proyección
import collections, json, os, re, subprocess, time
from jaiv import HOME
from jaiv.textos import t
from jaiv.config import abrir_estado, asegurar_estado, ejecutable, escribir_estado, nombre_auto, setup
from jaiv.comun import dur, ts_epoch
from jaiv.ui import lim_ui
from jaiv.tarjetas import reinicio_epoch, segundos_hasta
# jaiv:fin
USO_CADA_S = 300
USO_ESCALON_S = 60  # entre el refresco de una cuenta y el de la siguiente
USO_MAX_S = 60     # un /usage que tarda más se mata; se reintenta en el ciclo siguiente
USO_VIEJO_S = 600  # sobre esto, el porcentaje muestra su edad
ESTADO = HOME / ".local/state/jaiv"  # lo único que jAIv escribe (carpeta 0700, archivos 0600), fuera de la config: uso.json y uso.tsv, eventos.jsonl, cuentas.json, ventanas.json, resumen.json, panel.json, los pid de replies y los logs de ssh
USO_HISTORIA_MAX_B = 1_000_000  # uso.tsv pasa a uso.tsv.1 al llegar a este tamaño
RITMO_S = 6 * 3600    # la proyección usa el ritmo de las últimas 6 h de la ventana del límite
RITMO_MIN_S = 900     # con lecturas más juntas que esto, un punto de diferencia daría un ritmo absurdo
USO_RE = re.compile(r"^Current ([^:]+): (\d+)% used(?: · (?!resets )[^·]*?)*(?: · resets (.+?))?(?: \([^)]*\))?$")


class Uso:
    """Lee /usage de cada cuenta cada 5 min en segundo plano, sin guardar sesión (--no-session-persistence)."""

    def __init__(self, conf=None):
        self.datos, self.procs, self.ultimo, self.gastado = {}, {}, 0.0, 0.0  # gastado: lo que llevan los escalones del ciclo
        self.cola, self.fallos = [], collections.Counter()  # refrescos pendientes; lecturas sin datos seguidas
        self._hist = (None, {})  # (tamaño y fecha de uso.tsv, (etiqueta, límite) → [(ts, %)]): se relee solo si el archivo cambió
        self.cuentas, self.comandos, self.carpetas, self.activo, self._activo_conf, self.cada = [], {}, {}, True, None, USO_CADA_S
        self.configurar(conf or setup())

    def configurar(self, conf):
        """Cuentas y ajustes de la config; también al releerla con el panel abierto. Lo ya leído sigue a su carpeta,
        no a su nombre: devuelve nombre anterior → nombre nuevo de cada cuenta que sigue."""
        anteriores = self.carpetas
        self.cuentas = conf["cuentas"]
        self.carpetas = {x["nombre"]: str(x["dir"].resolve()) for x in self.cuentas}
        self.comandos = {x["nombre"]: x["comando"] for x in self.cuentas if x["comando"]}
        pasa = {a: n for a, c in anteriores.items() for n, c2 in self.carpetas.items() if c == c2}
        for cuenta in [c for c in self.procs if c not in pasa]:  # una cuenta que salió de la config
            proceso = self.procs.pop(cuenta)
            proceso.kill()
            proceso.wait()
        self.datos = {pasa[c]: d for c, d in self.datos.items() if c in pasa}
        self.procs = {pasa[c]: p for c, p in self.procs.items()}
        self.fallos = collections.Counter({pasa[c]: k for c, k in self.fallos.items() if c in pasa})
        self.cola = [pasa[c] for c in self.cola if c in pasa]
        if self.ultimo:  # con el panel ya andando, la cuenta nueva se lee en el siguiente escalón
            self.cola += [c for c in self.comandos if c not in pasa.values() and c not in self.cola]
        if conf["uso_activo"] != self._activo_conf:  # --sin-uso lo apaga a mano: solo lo cambia la config si ella cambia
            self.activo = self._activo_conf = conf["uso_activo"]
        self.cada = max(conf["uso_cada"], USO_ESCALON_S * len(self.comandos))  # que la cola avance antes de rearmarse
        return pasa

    @staticmethod
    def _lectura(v):
        numero = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
        return (isinstance(v, dict) and numero(v.get("ts")) and isinstance(v.get("limites"), list) and isinstance(v.get("extra", ""), str)
                and all(isinstance(x, list) and len(x) == 3 and isinstance(x[0], str) and numero(x[1]) and isinstance(x[2], str)
                        for x in v["limites"]))

    @staticmethod
    def _guardado():
        """uso.json: clave → lectura. Lo que no tiene forma de lectura se descarta, entrada por entrada."""
        try:
            d = json.loads((ESTADO / "uso.json").read_text())
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in d.items() if Uso._lectura(v)} if isinstance(d, dict) else {}

    def _claves(self, x):
        """Bajo qué claves pudo guardarse la lectura de una cuenta: su carpeta y, en versiones anteriores, su nombre
        (el actual o el que sale de la carpeta, que es el que tenía antes de ponerle un alias)."""
        ajenos = {y["nombre"] for y in self.cuentas if y is not x}
        auto = nombre_auto(x["dir"])
        return [str(x["dir"].resolve()), x["nombre"]] + ([auto] if auto not in ajenos else [])

    def _migrado(self):
        """Lo guardado, con cada lectura bajo la carpeta de su cuenta (antes iba por nombre)."""
        guardado, usadas, por_carpeta = self._guardado(), set(), {}
        for x in self.cuentas:
            claves = self._claves(x)
            usadas.update(claves)
            lecturas = [guardado[k] for k in claves if k in guardado]
            if lecturas:
                por_carpeta[claves[0]] = max(lecturas, key=lambda d: d["ts"])
        return {k: v for k, v in guardado.items() if k not in usadas} | por_carpeta

    def cargar(self):
        """Reutiliza las lecturas guardadas que no han vencido; con todas, no vuelve a leer hasta que venzan."""
        ahora, guardado = time.time(), self._migrado()
        for x in self.cuentas:
            d = guardado.get(str(x["dir"].resolve()))
            if d and ahora - d["ts"] < self.cada and d["limites"]:
                self.datos[x["nombre"]] = d | {"limites": [tuple(l) for l in d["limites"]], "extra": d.get("extra", "")}
        if self.comandos and all(cuenta in self.datos for cuenta in self.comandos):
            self.ultimo = min(self.datos[cuenta]["ts"] for cuenta in self.comandos)

    def _guardar(self, cuenta, leido):
        try:
            asegurar_estado()
            nuevo = ESTADO / f"uso.json.{os.getpid()}"  # con dos jAIv abiertos, nadie lee un archivo a medias
            escribir_estado(nuevo, json.dumps(self._migrado() | {self.carpetas[cuenta]: leido}, ensure_ascii=False))
            os.replace(nuevo, ESTADO / "uso.json")
            hora = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(leido["ts"]))
            etiqueta = self._etiqueta(cuenta)
            historia = ESTADO / "uso.tsv"
            if historia.exists() and historia.stat().st_size > USO_HISTORIA_MAX_B:
                os.replace(historia, ESTADO / "uso.tsv.1")
            with abrir_estado(historia, "a") as fh:
                fh.write("".join(f"{hora}\t{etiqueta}\t{n}\t{pct}\t{reset}\n" for n, pct, reset in leido["limites"]))
        except OSError:
            pass  # sin dónde escribir se pierde la historia, no el panel

    def _etiqueta(self, cuenta):
        """Cómo se llama la cuenta en uso.tsv: sale de la carpeta, así un alias no parte la historia."""
        d = next(x["dir"] for x in self.cuentas if x["nombre"] == cuenta)
        return nombre_auto(d) if d.parent == HOME else str(d)

    def _historia(self):
        try:
            st = (ESTADO / "uso.tsv").stat()
            firma = (st.st_size, st.st_mtime_ns)
        except OSError:
            return {}
        if self._hist[0] != firma:
            puntos = collections.defaultdict(list)
            try:
                filas = (ESTADO / "uso.tsv").read_text().splitlines()
            except OSError:
                filas = []
            for ln in filas:
                hora, _, resto = ln.partition("\t")
                campos = resto.split("\t")
                if len(campos) >= 3 and campos[2].isdigit() and ts_epoch(hora):
                    puntos[campos[0], campos[1]].append((ts_epoch(hora), int(campos[2]), campos[3] if len(campos) > 3 else ""))
            self._hist = (firma, puntos)
        return self._hist[1]

    def proyeccion(self, cuenta, limite, ahora=None):
        """(% por hora, segundos hasta el 100 %) con las lecturas de la ventana actual del límite; None si no hay
        dos lecturas separadas que suban. Un porcentaje que baja es el reinicio del límite: lo anterior no cuenta."""
        ahora = ahora or time.time()
        try:
            puntos = self._historia().get((self._etiqueta(cuenta), limite), [])
        except StopIteration:  # una cuenta que ya no está en la config
            return None
        ventana = []
        for ts, pct, reset in reversed(puntos):
            if ventana and pct > ventana[-1][1]:
                break
            # con el panel cerrado el reinicio puede pasar sin que se vea bajar el %: cambió el reinicio que se anunciaba
            # (más de una hora de diferencia: «8:59am» y «9am» son el mismo)
            nuevo, este = reinicio_epoch(ventana[-1][2], ventana[-1][0]) if ventana else None, reinicio_epoch(reset, ts)
            if nuevo is not None and este is not None and abs(nuevo - este) > 3600:
                break
            ventana.append((ts, pct, reset))
        ventana = [x[:2] for x in reversed(ventana) if x[0] >= ahora - RITMO_S]
        if len(ventana) < 2:
            return None
        (t0, p0), (t1, p1) = ventana[0], ventana[-1]
        if t1 - t0 < RITMO_MIN_S or p1 <= p0 or p1 >= 100:
            return None
        ritmo = (p1 - p0) / (t1 - t0) * 3600
        return ritmo, max(0.0, (100 - p1) / ritmo * 3600 - (ahora - t1))

    def ritmo_txt(self, cuenta, limite, reset, ahora):
        """(«+6 %/h», «100 % en ~4h40», llega antes del reinicio, «en 9h30») o None."""
        proy = self.proyeccion(cuenta, limite, ahora)
        if not proy:
            return None
        ritmo, falta = proy
        hasta_reset = segundos_hasta(reset, ahora) if reset else None
        return (f"+{round(ritmo, 1):g} %/h", t("uso.ritmo100", x=dur(falta)), hasta_reset is not None and falta < hasta_reset,
                t("uso.en_corto", x=dur(hasta_reset)) if hasta_reset is not None else "")

    def tick(self):
        ahora = time.time()
        for cuenta, p in list(self.procs.items()):
            if p.poll() is not None:
                leido = self._leer(p.stdout.read() if p.stdout else "", ahora)
                if leido["limites"] or not self.datos.get(cuenta, {}).get("limites"):
                    self.datos[cuenta] = leido  # una lectura fallida no borra la buena: queda con su hora
                if leido["limites"]:
                    self._guardar(cuenta, leido)
                    del self.fallos[cuenta]
                else:
                    self.fallos[cuenta] += 1
            elif ahora - self.ultimo >= USO_MAX_S:
                p.kill()
                p.wait()
                self.datos.setdefault(cuenta, self._leer("", ahora))
                self.fallos[cuenta] += 1
            else:
                continue
            del self.procs[cuenta]
        if not self.activo or self.procs:
            return
        lanzar = []
        # el ciclo dura lo que `cada`, escalones incluidos: con la cola vacía solo falta lo que no se gastó en ellos
        espera = self.cada if self.cola else max(USO_ESCALON_S, self.cada - self.gastado)
        if ahora - self.ultimo >= espera:  # sin una lectura buena, todas juntas; las demás, de a una
            lanzar = [x for x in self.comandos if not self.datos.get(x, {}).get("limites")]
            self.cola = [x for x in self.comandos if x not in lanzar]
            if not lanzar:
                lanzar, self.cola = self.cola[:1], self.cola[1:]
            self.gastado = 0.0
        elif self.cola and ahora - self.ultimo >= USO_ESCALON_S:
            lanzar, self.cola = self.cola[:1], self.cola[1:]
            self.gastado += ahora - self.ultimo
        if not lanzar:
            return
        self.ultimo = ahora
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "CLAUDECODE", "CLAUDE_CODE_SESSION_ID")}
        for cuenta in lanzar:
            binario, *resto = self.comandos[cuenta]
            try:
                self.procs[cuenta] = subprocess.Popen(
                    [ejecutable(binario) or binario, *resto, "-p", "--no-session-persistence", "/usage"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True, cwd=str(HOME),
                    env=env, start_new_session=True)
            except OSError:
                self.datos.setdefault(cuenta, self._leer("", ahora))
                self.fallos[cuenta] += 1

    def cerrar(self):
        """Los /usage corren en su propia sesión: sin matarlos quedan huérfanos al salir."""
        for p in self.procs.values():
            if p.poll() is None:
                p.kill()
                p.wait()
        self.procs = {}

    def esperar(self, max_s=25):
        fin = time.time() + max_s
        self.tick()
        while self.procs and time.time() < fin:
            time.sleep(0.3)
            self.tick()

    @staticmethod
    def edad(d, ahora):
        return t("uso.edad", x=dur(ahora - d["ts"])) if d and d["limites"] and ahora - d["ts"] > USO_VIEJO_S else ""

    @staticmethod
    def _leer(out, ahora):
        lim, extra = [], ""
        for ln in out.splitlines():
            m = USO_RE.match(ln.strip())
            if m:
                n = m[1]
                n = "semana" if n.startswith("week (all") else n[6:-1] if n.startswith("week (") else "5h" if "session" in n else n
                lim.append((n, int(m[2]), (m[3] or "").replace(" at ", " ")))
            elif ln.startswith("Last 24h"):
                extra = ln.strip()
        return {"ts": ahora, "limites": lim, "extra": extra}

    def eventos(self):
        """Avisos únicos al cruzar 90 % y 100 % de un límite."""
        ev = {}
        for cuenta, d in self.datos.items():
            for n, pct, reset in d["limites"]:
                for umbral in (90, 100):
                    if pct >= umbral:
                        ev[f"uso:{cuenta}:{n}:{umbral}"] = t("uso.evento", cuenta=cuenta, n=lim_ui(n), pct=pct, reset=reset)
        return ev


