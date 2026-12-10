# jaiv:solo-fuente
# EstadoPR (gh); aquí también quedan las constantes de memoria y de los argumentos de claude
import json, re, subprocess, tempfile, time
from pathlib import Path
from jaiv.config import ejecutable
# jaiv:fin
GH = "gh"            # el estado de los PR se consulta solo si hay gh
PR_CADA_S = 60       # un PR se consulta a lo más cada tanto
PR_MAX_S = 20        # un gh que tarda más se corta
PR_UNA_MAX_S = 3     # la captura de una vez no espera a gh más que esto en total (el panel en vivo sigue en segundo plano)
PR_EN_PARALELO = 3
PR_FALLA = ("FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR")
PR_ESPERA = ("IN_PROGRESS", "QUEUED", "PENDING", "WAITING", "REQUESTED", "EXPECTED")
PR_COLOR = {"fallando": "1;31", "esperando CI": "33", "cambios pedidos": "31", "listo para revisar": "1;36",
            "aprobado": "1;32", "borrador": "90", "mergeado": "35", "cerrado": "90"}
MEM_CADA_S = 10
MEM_SWAP_MAX = 8  # GB: mismo umbral que mem-gate, desde aquí cuenta como crítica
MEMINFO = Path("/proc/meminfo")  # Linux
MEM_MIN = 1       # GB disponibles bajo los que se avisa
CLAUDE_ARGS = re.compile(r"^(?:/[^ ]*(?: [^ /-][^ ]*)*/)?claude(?: |$)")  # el ejecutable es claude, con o sin ruta
SID_ARGS = re.compile(r"--(?:session-id|resume) ([0-9a-f-]{36})")
FLAG_SESION = re.compile(r"--(?:session-id|resume) (\S+)")
SOLO_FLAGS = re.compile(r"(?: --[a-z-]+(?: [^ -]\S*)?)*\s*$")


def estado_pr(d):
    """`gh pr view --json state,statusCheckRollup,reviewDecision` → fallando · esperando CI · borrador · cambios pedidos ·
    aprobado · listo para revisar · mergeado · cerrado."""
    if d.get("state") in ("MERGED", "CLOSED"):
        return "mergeado" if d["state"] == "MERGED" else "cerrado"
    rollup = d.get("statusCheckRollup") if isinstance(d.get("statusCheckRollup"), list) else []
    # un CheckRun trae conclusion (o status si sigue corriendo); un StatusContext, state
    estados = [str(x.get("conclusion") or x.get("state") or x.get("status") or "").upper() for x in rollup if isinstance(x, dict)]
    if any(e in PR_FALLA for e in estados):
        return "fallando"
    if any(e in PR_ESPERA for e in estados):
        return "esperando CI"
    if d.get("isDraft") is True:
        return "borrador"
    return {"CHANGES_REQUESTED": "cambios pedidos", "APPROVED": "aprobado"}.get(d.get("reviewDecision"), "listo para revisar")


class EstadoPR:
    """Estado de los PR con `gh pr view`, en segundo plano. Sin gh en el PATH no hace nada."""

    def __init__(self):
        self.datos = {}  # url → (cuándo se pidió, último estado conocido o None)
        self.procs = {}  # url → (proceso, archivo con su salida, cuándo arrancó)

    def estado(self, url):
        return self.datos.get(url, (0, None))[1]

    def _termina(self, url, ok_salida, ahora):
        previo = self.estado(url)  # una lectura que falla no borra lo último que se supo
        try:
            d = json.loads(ok_salida) if ok_salida else None
        except ValueError:
            d = None
        self.datos[url] = (ahora, estado_pr(d) if isinstance(d, dict) else previo)

    def tick(self, urls):
        binario = ejecutable(GH)
        if not binario:
            return
        ahora = time.time()
        for url, (p, f, t0) in list(self.procs.items()):
            if p.poll() is None and ahora - t0 <= PR_MAX_S:
                continue
            if p.poll() is None:
                p.kill()
                p.wait()
            f.seek(0)
            self._termina(url, f.read() if p.returncode == 0 else "", ahora)
            f.close()
            del self.procs[url]
        for url in urls:
            if len(self.procs) >= PR_EN_PARALELO:
                break
            ts, est = self.datos.get(url, (0, None))
            if url in self.procs or est in ("mergeado", "cerrado") or ahora - ts < PR_CADA_S or not re.fullmatch(r"https://\S+", url):
                continue
            salida = tempfile.TemporaryFile(mode="w+")  # por archivo: un JSON grande no llena el pipe y bloquea a gh
            try:
                self.procs[url] = (subprocess.Popen([binario, "pr", "view", url, "--json", "state,statusCheckRollup,reviewDecision,isDraft"],
                                                    stdout=salida, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True,
                                                    start_new_session=True), salida, ahora)
            except OSError:
                salida.close()
                self.datos[url] = (ahora, est)

    def esperar(self, urls, max_s=20):
        fin = time.time() + max_s
        self.tick(urls)
        while self.procs and time.time() < fin:
            time.sleep(0.1)
            self.tick(urls)

    def cerrar(self):
        for p, f, _ in self.procs.values():
            if p.poll() is None:
                p.kill()
                p.wait()
            f.close()
        self.procs = {}


