# jaiv:solo-fuente
# primitivas de dibujo: anchos, recortes y textos de interfaz por estado
import re, textwrap, unicodedata
from jaiv import NO_COLOR
from jaiv.textos import TEXTOS, idioma, t
# jaiv:fin
def ancho(s):
    return sum(0 if unicodedata.combining(ch) else 2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


def ajustar(s, w):
    """Texto de una línea con ancho visible exacto w (descarta caracteres dobles como emoji)."""
    # una sola pasada que para al llenarse: se llama miles de veces por cuadro y con textos muy largos
    out, usado, corte = [], 0, 0
    for ch in s:
        if ch < " ":
            ch = " "
        elif unicodedata.east_asian_width(ch) in "WF":
            continue
        usado += 0 if unicodedata.combining(ch) else 1
        if usado > w:
            del out[corte:]
            out.append("…")
            return "".join(out) + " " * max(0, w - ancho(out))
        out.append(ch)
        if usado < w:
            corte = len(out)
    return "".join(out) + " " * max(0, w - usado)


ANSI = re.compile(r"(\x1b\[[0-9;]*m)")


def recortar(linea, w):
    """Línea ya coloreada a lo más w columnas visibles: así la terminal nunca la envuelve."""
    partes = ANSI.split(linea)  # las posiciones impares son códigos de color
    partes[::2] = ["".join(ch if ch >= " " else " " for ch in t) for t in partes[::2]]
    if ancho("".join(partes[::2])) <= w:
        return "".join(partes)
    out, libre = "", w - 1
    for i, parte in enumerate(partes):
        if i % 2:
            out += parte
            continue
        for ch in parte:
            if ancho(ch) > libre:
                return out + "…" + ("" if NO_COLOR else "\x1b[0m")
            out, libre = out + ch, libre - ancho(ch)
    return out


def envolver(txt, w):
    return [l for par in (txt.splitlines() or [""]) for l in (textwrap.wrap(par, max(10, w)) or [""])]


ESTADOS_UI = ("est.espera_input", "est.reposo", "est.shell_bg", "est.pregunta", "est.plan", "est.necesita", "est.pensando", "est.ejecutando_sin", "est.ejecutando", "est.espera_larga",
              "est.sondeando", "est.max", "est.sub1", "est.subn", "est.bg1", "est.bgn", "est.durmiendo", "est.despierta",
              "est.api_reint", "est.api", "est.interrumpida", "est.vacia", "est.turno_sin", "est.sin_res", "est.terminado",
              "est.pregunta_w", "est.bloqueado", "est.error", "est.corriendo", "est.activo", "est.inactivo", "est.terminando",
              "est.ilegible")
ALARMAS_UI = {"compactar": "alarma.compactar", "¿colgado?": "alarma.colgado", "bypass sin guard": "alarma.sin_guard"}


def est_ui(est):
    """El estado interno (en español: el código lo compara en todas partes) en el idioma elegido, solo para mostrarlo.
    Lo que no reconoce, como lo escribió un worker, queda tal cual."""
    if idioma() == "es":
        return est
    permiso = est.endswith(" (¿permiso?)")
    trozos = []
    for seg in est.removesuffix(" (¿permiso?)").split(" · "):
        for k in ESTADOS_UI:
            trozos_es = re.split(r"\{(\w+)\}", TEXTOS["es"][k])  # literal, campo, literal…
            patron = "".join(f"(?P<{x}>.+)" if i % 2 else re.escape(x) for i, x in enumerate(trozos_es))
            mt = re.fullmatch(patron, seg)
            if mt:
                seg = t(k, **mt.groupdict())
                break
        trozos.append(seg)
    return " · ".join(trozos) + (f" ({t('est.permiso')})" if permiso else "")


def lim_ui(nombre):
    """El nombre de un límite de /usage: «semana» es el semanal de todos los modelos; los demás (5h, un modelo) van tal cual."""
    return t("lim.semana") if nombre == "semana" else nombre


PR_UI = {"listo para revisar": "pr.listo", "esperando CI": "pr.ci", "cambios pedidos": "pr.cambios", "fallando": "pr.fallando",
         "borrador": "pr.borrador", "aprobado": "pr.aprobado", "mergeado": "pr.mergeado", "cerrado": "pr.cerrado"}


def pr_ui(estado):
    """El estado de un PR (interno) en el idioma elegido; lo que no es de jAIv (MERGED, CLOSED…) queda tal cual."""
    return t(PR_UI[estado]) if estado in PR_UI else estado


def tipo_ui(tipo):
    return t("tipo." + tipo) if tipo in ("escritorio", "terminal", "headless") else tipo


def alarma_ui(alarma):
    return t(ALARMAS_UI[alarma]) if alarma in ALARMAS_UI else alarma


def motivo_ui(motivo):
    """El motivo de un aviso (interno, en español) en el idioma elegido."""
    if idioma() == "es":
        return motivo
    if motivo == "¿permiso?":
        return t("est.permiso")
    if motivo.startswith("abrió PR #"):
        return t("pr_abrio", n=motivo.split("#", 1)[1])
    return t({"loop": "motivo.loop", "compactar el contexto": "motivo.compactar"}[motivo]) if motivo in ("loop", "compactar el contexto") \
        else alarma_ui(motivo) if motivo in ALARMAS_UI else est_ui(motivo)


