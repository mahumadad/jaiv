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


def procesos_vivos():
    """pid → (ppid, args, CLAUDE_CODE_SESSION_ID de su entorno o None). El entorno solo se lee en los claude."""
    try:
        ps = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,args="], capture_output=True, text=True, errors="replace").stdout
    except OSError:
        return {}
    tabla = {}
    for ln in ps.splitlines():
        p = ln.split(None, 2)
        if len(p) == 3 and p[0].isdigit() and p[1].isdigit():
            tabla[int(p[0])] = (int(p[1]), p[2])
    claudes = {pid for pid, (_, args) in tabla.items() if CLAUDE_ARGS.match(args)}
    entornos = {}
    if claudes:
        try:
            ps = subprocess.run(["ps", "-axEww", "-o", "pid=,args="],  # macOS solo muestra el entorno con -ax, no con -p
                                capture_output=True, text=True, errors="replace").stdout
        except OSError:
            ps = ""
        for ln in ps.splitlines():
            pid, _, resto = ln.strip().partition(" ")
            args = tabla[int(pid)][1] if pid.isdigit() and int(pid) in claudes else None
            if args is not None and resto.startswith(args + " "):  # detrás de los argumentos reales va el entorno: un prompt no lo es
                sid = re.search(r"(?:^| )CLAUDE_CODE_SESSION_ID=([0-9a-f-]{36})(?= |$)", resto[len(args):])
                entornos[int(pid)] = sid[1] if sid else None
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


