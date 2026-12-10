# jaiv:solo-fuente
# Resumenes: una línea por sesión
import collections, json, os, signal, subprocess, tempfile, time
from jaiv.textos import t
from jaiv.config import asegurar_estado, ejecutable, escribir_estado
from jaiv.transcripts import corto, limpio
from jaiv.ui import est_ui
from jaiv.uso import ESTADO
# jaiv:fin
RESUMEN_CADA_S = 30      # una sesión se resume a lo más cada tanto, y solo si su transcript cambió
RESUMEN_MAX_S = 60       # una llamada que tarda más se mata
RESUMEN_EN_PARALELO = 2  # llamadas a la vez
RESUMEN_POR_HORA = 30    # tope de llamadas por hora y por panel, sean cuantas sean las sesiones
RESUMEN_LARGO = 110      # caracteres de la línea
RESUMEN_GUARDA = 200     # sesiones que recuerda resumen.json


class Resumenes:
    """Una línea por sesión escrita por Haiku: `<comando de la cuenta de [resumen]> -p --model haiku`, en segundo plano, con
    caché en ESTADO/resumen.json. Una sesión se resume solo si su transcript cambió y pasaron RESUMEN_CADA_S desde la última
    vez. Sin [resumen] cuenta (o con activo = false) no hace nada."""

    def __init__(self, conf):
        self.comando, self.procs, self.datos = None, {}, {}  # procs: sid → (proceso, su salida, cuándo arrancó, mtime que resumía)
        self.llamadas = collections.deque()  # cuándo se lanzó cada llamada de la última hora
        self.configurar(conf)
        self.datos = self.leer()

    @staticmethod
    def leer():
        """Lo que hay en resumen.json (otro panel también lo escribe); lo que no tiene la forma se ignora."""
        try:
            d = json.loads((ESTADO / "resumen.json").read_text())
        except (OSError, ValueError):
            return {}
        return {sid: x for sid, x in (d.items() if isinstance(d, dict) else ())
                if isinstance(x, dict) and isinstance(x.get("texto"), str) and all(isinstance(x.get(k), (int, float)) for k in ("mtime", "t"))}

    def configurar(self, conf):
        r = conf.get("resumen") or {}
        cuenta = next((x for x in conf["cuentas"] if x["nombre"] == r.get("cuenta") and x["comando"]), None)
        self.comando = cuenta["comando"] if cuenta and r.get("activo", True) else None

    def texto(self, sid):
        return self.datos.get(sid, {}).get("texto", "") if self.comando else ""

    def guardar(self):
        todo = self.leer()  # se mezcla con lo de otros paneles: gana lo más reciente de cada sesión
        todo.update({sid: x for sid, x in self.datos.items() if x["t"] >= todo.get(sid, {}).get("t", 0)})
        recientes = dict(sorted(todo.items(), key=lambda kv: kv[1]["t"])[-RESUMEN_GUARDA:])
        try:
            asegurar_estado()
            nuevo = ESTADO / f"resumen.json.{os.getpid()}"
            escribir_estado(nuevo, json.dumps(recientes, ensure_ascii=False))
            os.replace(nuevo, ESTADO / "resumen.json")
        except OSError:
            pass  # sin caché solo se vuelve a preguntar

    @staticmethod
    def extracto(it):
        s = it["s"]
        return "\n".join([t("resumen.pedido_x", x=corto(s.primer or s.input, 600)), t("resumen.estado", x=est_ui(it["est"])),
                          t("resumen.accion", x=corto(s.accion, 200)), t("resumen.mensaje", x=corto(s.texto_entero or s.texto, 800))])

    def tick(self, items):
        if not self.comando:
            return
        ahora = time.time()
        for sid, (p, salida, t0, mtime) in list(self.procs.items()):
            if p.poll() is None and ahora - t0 <= RESUMEN_MAX_S:
                continue
            if p.poll() is None:  # colgada: se mata con todo lo que lanzó
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    p.kill()
                p.wait()
            salida.seek(0)
            linea = next((ln.strip() for ln in (salida.read() if p.returncode == 0 else "").splitlines() if ln.strip()), "")
            salida.close()
            del self.procs[sid]
            # un intento que falla también cuenta: no se repite hasta que el transcript cambie
            self.datos[sid] = {"mtime": mtime, "t": ahora, "texto": corto(limpio(linea, 400), RESUMEN_LARGO) or self.datos.get(sid, {}).get("texto", "")}
            self.guardar()
        while self.llamadas and ahora - self.llamadas[0] >= 3600:
            self.llamadas.popleft()
        for it in items:
            if len(self.procs) >= RESUMEN_EN_PARALELO or len(self.llamadas) >= RESUMEN_POR_HORA:
                break
            s, d = it["s"], self.datos.get(it["sid"])
            if "maquina" in it or it["tipo"].startswith("⤷") or it["extra"] or s.fase == "vacía" or it["sid"] in self.procs \
                    or (d and (s.mtime <= d["mtime"] or ahora - d["t"] < RESUMEN_CADA_S)):
                continue
            en_disco = self.leer().get(it["sid"])  # otro panel pudo resumirla ya con este mismo transcript
            if en_disco and en_disco["mtime"] >= s.mtime:
                self.datos[it["sid"]] = en_disco
                continue
            salida, entrada = tempfile.TemporaryFile(mode="w+"), tempfile.TemporaryFile(mode="w+")
            entrada.write(self.extracto(it))
            entrada.seek(0)
            asegurar_estado()
            env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "CLAUDECODE", "CLAUDE_CODE_SESSION_ID")}
            binario, *resto = self.comando
            # sin herramientas ni MCP ni skills, en la carpeta de estado (no en la del panel), con el extracto por stdin; --tools va
            # al final porque toma varios valores
            args = [ejecutable(binario) or binario, *resto, "-p", t("resumen.pedido"), "--model", "haiku", "--no-session-persistence",
                    "--strict-mcp-config", "--disable-slash-commands", "--tools", ""]
            try:
                self.procs[it["sid"]] = (subprocess.Popen(args, stdin=entrada, stdout=salida, stderr=subprocess.DEVNULL, env=env, text=True,
                                                          cwd=ESTADO, start_new_session=True), salida, ahora, s.mtime)
                self.llamadas.append(ahora)
            except OSError:
                salida.close()
                self.datos[it["sid"]] = {"mtime": s.mtime, "t": ahora, "texto": d["texto"] if d else ""}
            entrada.close()

    def cerrar(self):
        for p, salida, *_ in self.procs.values():
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    p.kill()
                p.wait()
            salida.close()
        self.procs = {}


