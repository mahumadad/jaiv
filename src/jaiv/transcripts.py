# jaiv:solo-fuente
# lectura de transcripts: texto de mensajes, subagentes, padres
import json, re, subprocess, time
from jaiv.identidad import filas_registro, proyectos
from jaiv.procesos import Foto
# jaiv:fin
def leer_padres(horas):
    desde = time.time() - horas * 3600
    return [dict(zip(("ts", "padre", "hijo", "rol", "dir", "cfg"), f)) for f in filas_registro() if f[0] >= desde]


def ubicar(ids):
    """id de sesión → ruta del transcript."""
    rutas = {}
    for d in (d for p in proyectos() if p.is_dir() for d in p.iterdir()):
        for sid in ids - rutas.keys():
            f = d / f"{sid}.jsonl"
            if f.exists():
                rutas[sid] = f
    return rutas


def corto(v, n=70):
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def limpio(v, n=200, saltos=False):
    """Texto de otra máquina sin caracteres de control (un ESC de allá no debe mover tu terminal), acotado a n."""
    return "".join(ch for ch in v if ch.isprintable() or saltos and ch == "\n")[:n]


BG_MAX_S = 6 * 3600  # una tarea en segundo plano sin aviso por más de esto se da por perdida
BG_QUIETO_S = 3600   # y con el transcript quieto más de esto también (sesión cerrada: muere sin avisar)


BLOQUE_INTERNO = re.compile(
    r"<(system-reminder|task-notification|side-sessions-event|command-name|command-message|command-args|"
    r"local-command-caveat|local-command-stdout|local-command-stderr|bash-input|bash-stdout|bash-stderr|"
    r"ci-monitor-event|cross-session-message|fork-boilerplate|artifact-view-context)(?:\s[^>]*)?>.*?</\1[^>]*>", re.S)
PEGADO = re.compile(r"</?pasted_content[^>]*>")


def texto_crudo(content):
    """Todo el texto de un mensaje, incluidos los resultados de herramientas."""
    if isinstance(content, str):
        return content
    partes = []
    for b in content if isinstance(content, list) else ():
        if not isinstance(b, dict):
            continue
        c = b.get("text") if b.get("type") == "text" else b.get("content")
        if isinstance(c, list):
            c = " ".join(x.get("text", "") for x in c if isinstance(x, dict))
        partes.append(c if isinstance(c, str) else "")
    return " ".join(partes)


def texto_usuario(content):
    """Lo que pediste en un mensaje de usuario, sin los bloques que antepone el harness; None si no queda nada."""
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    partes = []
    for b in content if isinstance(content, list) else ():
        t = b.get("text") if isinstance(b, dict) and b.get("type") == "text" else None
        if not isinstance(t, str):
            continue
        t = t.strip()
        while interno := BLOQUE_INTERNO.match(t):  # solo al principio: citar la etiqueta en tu texto no la borra
            t = t[interno.end():].strip()
        if t.startswith("<pasted_content"):  # lo que pegaste sí es tuyo
            t = PEGADO.sub("", t).strip()
        elif t.startswith("<"):  # un bloque que no conocemos no se toma como pedido
            continue
        if t:
            partes.append(t)
    return "\n".join(partes) or None


ITEM_DE_LISTA = re.compile(r"^(?:[-*•]|\d+[.)]|[A-Za-z][.)])\s")


def termina_en_pregunta(mensaje):
    """¿El mensaje termina pidiéndote algo? Su última frase es una pregunta, aunque la sigan opciones en lista, una nota
    entre paréntesis o el cierre de un énfasis. Una pregunta dentro de un bloque de código no cuenta."""
    mensaje = mensaje.strip()
    if mensaje.count("```") % 2:
        return False
    pregunta = lambda ln: re.sub(r"[\s*_`\"'»”]+$", "", re.sub(r"(?:\s*\([^()]*\))+\s*$", "", ln)).endswith("?")
    lineas = [ln.strip() for ln in mensaje.splitlines() if ln.strip()]
    if lineas and pregunta(lineas[-1]):
        return True
    while len(lineas) > 1 and ITEM_DE_LISTA.match(lineas[-1]):  # las opciones van después de la pregunta
        lineas.pop()
        if pregunta(lineas[-1]) and not ITEM_DE_LISTA.match(lineas[-1]):
            return True
    return False


def resumen_herramienta(name, inp):
    if isinstance(inp, dict):
        for k in ("command", "file_path", "pattern", "url", "description", "prompt"):
            if k in inp:
                return f"{name}: {corto(inp[k], 60)}"
    return f"{name}: {corto(inp, 60)}"


def subagentes(f):
    """Subagentes (herramienta Agent) de una sesión, más recientes primero."""
    d = f.with_suffix("") / "subagents"
    out = []
    for m in d.glob("*.meta.json") if d.is_dir() else ():
        t = m.with_name(m.name.replace(".meta.json", ".jsonl"))
        try:
            meta = json.loads(m.read_text())
        except (OSError, ValueError):
            continue
        meta = meta if isinstance(meta, dict) else {}
        out.append({"id": m.name.split(".")[0].removeprefix("agent-"), "meta": meta,
                    "ruta": t if t.exists() else None,
                    "mtime": (t if t.exists() else m).stat().st_mtime})
    return sorted(out, key=lambda s: s["mtime"], reverse=True)


def en_curso():
    filas = Foto.actual.sin_entorno() if Foto.actual else []
    if filas:  # en pleno refresco, de la foto que comparte con las demás
        return "".join(f"{args}\n" for _, _, args in filas)
    try:
        return subprocess.run(["ps", "-axo", "args"], capture_output=True, text=True).stdout
    except OSError:
        return ""


