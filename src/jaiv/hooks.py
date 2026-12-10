# jaiv:solo-fuente
# eventos de los hooks de Claude Code y lectura de settings
import json, re
from pathlib import Path
from jaiv.uso import ESTADO
from jaiv.agentes import AGENTES_VIGENCIA_S, EVENTOS_LEE_B, EVENTO_MAX_S, NECESITAN
# jaiv:fin
def eventos_hook():
    """sessionId → (cuándo, tipo) del último aviso de Notification que pide algo tuyo y que ningún evento posterior
    de esa sesión cierra. Lee solo el final de eventos.jsonl."""
    datos = b""
    for nombre in ("eventos.jsonl.1", "eventos.jsonl"):  # tras rotar, lo reciente puede estar al final del .1
        try:
            with (ESTADO / nombre).open("rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - EVENTOS_LEE_B))
                datos = (datos + f.read())[-EVENTOS_LEE_B:]
        except OSError:
            pass
    ultimo = {}
    for ln in datos.decode(errors="replace").splitlines():
        try:
            e = json.loads(ln)
            ts, sid = e["ts"], e["sid"]
            if isinstance(sid, str) and isinstance(ts, (int, float)):
                ultimo[sid] = (ts, e["evento"], e.get("tipo"))
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
    return {sid: (ts, tipo) for sid, (ts, _, tipo) in ultimo.items() if tipo in NECESITAN}


def necesita_de(sid, mtime, ahora, vista, eventos):
    """Por qué te necesita la sesión según el agent view (waiting) o el hook (aviso reciente); "" si no. Una lectura
    anterior a lo último que escribió la sesión (mtime: su transcript o sus subagentes) ya no vale: siguió."""
    leida = vista.get(sid) if sid in vista and ahora - vista[sid][0] < AGENTES_VIGENCIA_S else None
    espera = leida is not None and leida[1].get("status") == "waiting"
    motivos_ = []
    if espera:
        motivos_.append((leida[0], str(leida[1].get("waitingFor") or "input")))
    # si el agent view la leyó después del aviso, manda él: si espera ya marcó arriba y si no, el aviso quedó atrás
    if sid in eventos and ahora - eventos[sid][0] < EVENTO_MAX_S and not (leida and leida[0] > eventos[sid][0]):
        motivos_.append((eventos[sid][0], eventos[sid][1].replace("_", " ")))
    return next((motivo for ts, motivo in motivos_ if mtime <= ts + 2), "")


def declara_hook(archivo, evento, texto_=""):
    """¿Declara ese settings un hook de `evento` (con `texto_` en su comando)? Solo lectura."""
    try:
        hooks = json.loads(archivo.read_text())["hooks"][evento]
        return any(texto_ in str(h.get("command", "")) for g in hooks for h in g["hooks"]) if texto_ else bool(hooks)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def settings_de(carpeta, cwd=""):
    """Los settings que valen para una sesión: los de su cuenta y los de su proyecto."""
    carpetas = [carpeta] + ([Path(cwd) / ".claude"] if cwd else [])
    return [d / n for d in carpetas for n in ("settings.json", "settings.local.json")]


def hay_guard(carpeta, cwd=""):
    """¿Algún settings de la cuenta o del proyecto declara un hook PreToolUse?"""
    return any(declara_hook(f, "PreToolUse") for f in settings_de(carpeta, cwd))


NUMERADA = re.compile(r"^\s*\d+[.)]\s+(\S.*)$")


def partir_opciones(texto_):
    """(texto sin las opciones, opciones): solo las líneas numeradas «1) …» o «1. …» del último bloque contiguo, hasta 9.
    Las viñetas (-, *, •) y las letras («a)») son texto, no opciones que se elijan con un número."""
    lineas = texto_.splitlines()
    fin = next((i for i in range(len(lineas) - 1, -1, -1) if NUMERADA.match(lineas[i])), None)
    if fin is None:
        return texto_, []
    ini = fin
    while ini and NUMERADA.match(lineas[ini - 1]):
        ini -= 1
    return "\n".join(lineas[:ini] + lineas[fin + 1:]), [NUMERADA.match(ln)[1].strip() for ln in lineas[ini:fin + 1]][:9]


