# jaiv:solo-fuente
# procesos de claude vivos y su relación con las sesiones
import json, re, subprocess
from jaiv.prs import CLAUDE_ARGS, FLAG_SESION, SOLO_FLAGS
# jaiv:fin
def es_de_sesion(args, sid):
    """¿args es el claude de la sesión sid? El prompt va antes de los flags y puede citar ids: manda el último
    --session-id/--resume, y detrás de él solo pueden venir flags (--effort, --model)."""
    if sid not in args or not CLAUDE_ARGS.match(args):
        return False
    flags = list(FLAG_SESION.finditer(args))
    return bool(flags) and flags[-1][1] == sid and bool(SOLO_FLAGS.match(args, flags[-1].end()))


def corriendo(sid, procesos):
    return any(es_de_sesion(ln.strip(), sid) for ln in procesos.splitlines())


class Foto:
    """Lo que dice ps en un refresco, pedido a lo más una vez por forma aunque lo lean cuatro funciones: `with Foto():` abre un
    refresco y en_curso, procesos_vivos, pids_de_claude y procesos_con_entorno leen de ella; fuera de uno, cada una pregunta a ps."""
    actual = None

    def __init__(self):
        self._sin_entorno = self._con_entorno = None

    def __enter__(self):
        Foto.actual = self
        return self

    def __exit__(self, *_):
        Foto.actual = None

    def sin_entorno(self):
        """[(pid, ppid, args)] de todos los procesos; vacío si ps no contesta."""
        if self._sin_entorno is None:
            try:
                ps = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,args="], capture_output=True, text=True, errors="replace").stdout
            except OSError:
                ps = ""
            filas = (ln.split(None, 2) for ln in ps.splitlines())
            self._sin_entorno = [(int(p[0]), int(p[1]), p[2]) for p in filas if len(p) == 3 and p[0].isdigit() and p[1].isdigit()]
        return self._sin_entorno

    def con_entorno(self):
        """pid → sus argumentos y, detrás, su entorno; vacío si ps no contesta."""
        if self._con_entorno is None:
            try:
                ps = subprocess.run(["ps", "-axEww", "-o", "pid=,args="],  # macOS solo muestra el entorno con -ax, no con -p
                                    capture_output=True, text=True, errors="replace").stdout
            except OSError:
                ps = ""
            filas = (ln.strip().partition(" ") for ln in ps.splitlines())
            self._con_entorno = {int(pid): resto for pid, _, resto in filas if pid.isdigit()}
        return self._con_entorno


def procesos_vivos():
    """pid → (ppid, args, CLAUDE_CODE_SESSION_ID de su entorno o None). El entorno solo se lee en los claude."""
    foto = Foto.actual or Foto()
    tabla = {pid: (ppid, args) for pid, ppid, args in foto.sin_entorno()}
    claudes = {pid for pid, (_, args) in tabla.items() if CLAUDE_ARGS.match(args)}
    entornos = {}
    if claudes:
        for pid, resto in foto.con_entorno().items():
            args = tabla[pid][1] if pid in claudes else None
            if args is not None and resto.startswith(args + " "):  # detrás de los argumentos reales va el entorno: un prompt no lo es
                sid = re.search(r"(?:^| )CLAUDE_CODE_SESSION_ID=([0-9a-f-]{36})(?= |$)", resto[len(args):])
                entornos[pid] = sid[1] if sid else None
    return {pid: (ppid, args, entornos.get(pid)) for pid, (ppid, args) in tabla.items()}


def sid_de_args(args):
    """Id de sesión de un claude según sus argumentos: el último --session-id/--resume, con solo flags detrás."""
    flags = list(FLAG_SESION.finditer(args))
    if flags and SOLO_FLAGS.match(args, flags[-1].end()) and re.fullmatch(r"[0-9a-f-]{36}", flags[-1][1]):
        return flags[-1][1]
    return None


def sesion_de_pid(pid, lista):
    """sessionId de <config>/sessions/<pid>.json en alguna cuenta, si lo hay."""
    for x in lista:
        try:
            obj = json.JSONDecoder().raw_decode((x["dir"] / "sessions" / f"{pid}.json").read_text(errors="replace").lstrip())[0]
            if isinstance(obj["sessionId"], str):
                return obj["sessionId"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return None


def padres_por_proceso(procesos, lista):
    """hijo → padre (ids de sesión) de los claude vivos, sin padres.tsv; ver padres_con_origen."""
    return {hijo: padre for hijo, (padre, _) in padres_con_origen(procesos, lista).items()}


def padres_con_origen(procesos, lista):
    """hijo → (padre, origen) de los claude vivos, sin padres.tsv: el claude ancestro más cercano en el árbol de procesos
    (origen "process") y, si no hay, el CLAUDE_CODE_SESSION_ID de su entorno (lo hereda del Bash de la sesión que lo lanza;
    origen "env")."""
    claudes = {pid: v for pid, v in procesos.items() if CLAUDE_ARGS.match(v[1])}
    sids = {}

    def sid(pid):
        if pid not in sids:
            sids[pid] = sid_de_args(claudes[pid][1]) or sesion_de_pid(pid, lista)
        return sids[pid]
    padres = {}
    for pid, (ppid, _, entorno) in claudes.items():
        hijo = sid(pid)
        if not hijo:
            continue
        padre, visto = None, {pid}
        while padre is None and ppid in procesos and ppid not in visto:
            visto.add(ppid)
            if ppid in claudes and sid(ppid) not in (None, hijo):
                padre = sid(ppid)
            ppid = procesos[ppid][0]
        origen = "process"
        if not padre and entorno != hijo:
            padre, origen = entorno, "env"
        if padre:
            padres[hijo] = (padre, origen)
    return padres


