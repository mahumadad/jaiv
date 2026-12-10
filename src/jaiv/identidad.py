# jaiv:solo-fuente
# registros (padres.tsv), procesos de cada sesión y de qué cuenta es
import collections, json, os, subprocess
from pathlib import Path
from jaiv import HOME, PROJECTS, RUNS, _PROYECTOS, _REGISTROS
from jaiv.config import entorno_de_claudes, procesos_con_entorno
from jaiv.procesos import Foto, es_de_sesion
from jaiv.comun import ts_epoch
from jaiv.agentes import AGENTES_VIGENCIA_S
# jaiv:fin
def proyectos():
    return [PROJECTS] if PROJECTS else _PROYECTOS


def registros():
    return [RUNS] if RUNS else _REGISTROS


def ruta_run(nombre):
    """El archivo del primer registro que lo tenga (o dónde iría)."""
    dirs = registros() or [HOME / ".claude/runs"]
    return next((d / nombre for d in dirs if (d / nombre).exists()), dirs[0] / nombre)


def filas_registro():
    """Filas de todos los padres.tsv: (ts, padre, hijo, rol, carpeta, config del worker o "")."""
    filas = []
    for d in registros():
        try:
            lineas = (d / "padres.tsv").read_text().splitlines()
        except OSError:
            continue
        for ln in lineas:
            p = ln.split("\t")
            if len(p) in (5, 6) and p[1] != p[2]:  # un agente no es su propio padre: la familia entera desaparecería
                filas.append((ts_epoch(p[0]), *p[1:5], p[5] if len(p) == 6 else ""))  # fecha ilegible → 0
    return sorted(filas, key=lambda f: f[0]) if len(registros()) > 1 else filas


def pid_vivo(pid):
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:  # existe, es de otro usuario
        return True
    except OSError:
        return False


def pid_de_sesion(obj, f):
    """El pid de un sessions/<pid>.json: el del objeto o, si no lo trae, el del nombre del archivo."""
    return obj.get("pid") if isinstance(obj.get("pid"), int) else int(f.stem) if f.stem.isdigit() else 0


def archivos_de_sesion(lista):
    """sessionId → [(objeto, pid)] de <config>/sessions/<pid>.json con un status conocido. No mira si el proceso vive:
    eso solo se pregunta por las sesiones que se muestran (proceso_vivo)."""
    por_sesion = {}
    for x in lista:
        for f in x["dir"].glob("sessions/*.json"):
            try:  # Claude Code reescribe el archivo sin truncar: puede quedar basura detrás del objeto
                obj = json.JSONDecoder().raw_decode(f.read_text(errors="replace").lstrip())[0]
                if isinstance(obj["sessionId"], str) and obj.get("status") in ("waiting", "idle", "shell", "busy"):
                    por_sesion.setdefault(obj["sessionId"], []).append((obj, pid_de_sesion(obj, f)))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass
    return por_sesion


def pids_de_claude(archivos):
    """Los pids de esos archivos de sesión que siguen vivos y son un claude: un pid reciclado por otro programa no cuenta.
    Un solo ps para todos; sin ps solo se sabe si el pid existe."""
    pids = sorted({pid for c in archivos.values() for _, pid in c if pid > 0})
    if not pids:
        return set()
    filas = Foto.actual.sin_entorno() if Foto.actual else []
    if filas:  # en pleno refresco, de la foto que comparte con las demás
        return {pid for pid, _, args in filas if pid in pids and os.path.basename(args.split(" ")[0]).startswith("claude")}
    try:
        salida = subprocess.run(["ps", "-ww", "-o", "pid=,args=", "-p", ",".join(map(str, pids))],
                                capture_output=True, text=True, errors="replace", timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {pid for pid in pids if pid_vivo(pid)}
    claudes = set()
    for ln in salida.splitlines():
        pid, _, args = ln.strip().partition(" ")
        if pid.isdigit() and os.path.basename(args.split(" ")[0]).startswith("claude"):
            claudes.add(int(pid))
    return claudes


def proceso_vivo(candidatas, claudes):
    """El objeto de sesión más nuevo cuyo proceso sigue vivo y es claude; None si ninguno (sesión cerrada: vale el transcript)."""
    nuevo = lambda c: c[0]["updatedAt"] if isinstance(c[0].get("updatedAt"), (int, float)) else 0
    return next((obj for obj, pid in sorted(candidatas, key=nuevo, reverse=True) if pid in claudes), None)


def vigente(proc, seg, subs_mtime, sid, ahora, vista, eventos):
    """¿Sigue valiendo el status del archivo? No si hay evidencia posterior a statusUpdatedAt: un aviso del hook o una
    lectura waiting del agent view más nuevos, escrituras tras un waiting o un fin de turno tras un busy/shell. Claude Code
    a veces deja el status congelado mientras la sesión sigue."""
    desde = proc.get("statusUpdatedAt")
    if not isinstance(desde, (int, float)):
        return True
    desde /= 1000
    if sid in eventos and eventos[sid][0] > desde:
        return False
    if sid in vista and vista[sid][1].get("status") == "waiting" and vista[sid][0] > desde and ahora - vista[sid][0] < AGENTES_VIGENCIA_S:
        return False
    if proc["status"] == "waiting":
        return max(seg.mtime, subs_mtime) <= desde + 2
    if proc["status"] in ("busy", "shell"):
        return not (seg.fase == "fin" and (seg.t_fin or seg.mtime) > desde)
    return True


class Identidad:
    """De qué cuenta es cada sesión, de la fuente más fiable a la menos; sin datos, «?»."""

    def __init__(self, procesos, lista, filas=()):
        self.procesos, self._env, self.lista = procesos, None, lista
        self.sesiones = {}  # sessionId → cuenta, según <config>/sessions/<pid>.json
        carpetas = {x["dir"].resolve(): x["nombre"] for x in lista}
        self.workers = {f[2]: carpetas[d] for f in filas if f[5] and (d := Path(f[5]).resolve()) in carpetas}
        duenas = collections.defaultdict(list)  # carpeta projects → cuentas que la usan
        for x in lista:
            duenas[(x["dir"] / "projects").resolve()].append(x["nombre"])
        self.propias = {p: n[0] for p, n in duenas.items() if len(n) == 1}
        candidatas = collections.defaultdict(list)  # sessionId → (cuenta, objeto, archivo)
        for x in lista:
            for f in x["dir"].glob("sessions/*.json"):
                try:  # Claude Code reescribe el archivo sin truncar: puede quedar basura detrás del objeto
                    obj = json.JSONDecoder().raw_decode(f.read_text(errors="replace").lstrip())[0]
                    if isinstance(obj["sessionId"], str):
                        candidatas[obj["sessionId"]].append((x["nombre"], obj, f))
                except (OSError, ValueError, KeyError, TypeError):
                    pass
        for sid, c in candidatas.items():  # el mismo id en dos cuentas: gana el del proceso vivo y después el más nuevo
            self.sesiones[sid] = max(reversed(c), key=self._rango)[0] if len(c) > 1 else c[0][0]

    @staticmethod
    def _rango(candidata):
        _, obj, f = candidata
        pid = pid_de_sesion(obj, f)
        actualizado = obj.get("updatedAt")
        return pid > 0 and pid_vivo(pid), actualizado if isinstance(actualizado, (int, float)) else 0

    def _del_proceso(self, sid):
        """CLAUDE_CONFIG_DIR del claude vivo de esa sesión (sin la variable usa ~/.claude). El id se busca en los
        argumentos reales del proceso y la variable solo en su entorno: un prompt puede citar cualquiera de los dos."""
        solos = [a for ln in self.procesos.splitlines() if es_de_sesion(a := ln.strip(), sid)]
        if not solos:
            return None
        if self._env is None:
            self._env = entorno_de_claudes(procesos_con_entorno(), self.procesos, self.lista)
        for a, con_entorno, cuenta in self._env:
            if a in solos and con_entorno and cuenta:  # sin entorno visible no se sabe
                return cuenta
        return None

    def _de_la_carpeta(self, ruta):
        """La cuenta dueña de la carpeta projects donde está el transcript, si es de una sola: inferida."""
        nombre = self.propias.get(ruta.parent.parent.resolve())
        return f"{nombre}?" if nombre else None

    def de(self, sid, seg):
        return (seg.cuenta or self.sesiones.get(sid) or self._del_proceso(sid) or self.workers.get(sid)
                or self._de_la_carpeta(seg.ruta) or "?")


