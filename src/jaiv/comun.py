# jaiv:solo-fuente
# constantes de layout, umbrales, temas y ventanas de contexto; formato de números y tiempos
import json, os, re, time
from datetime import datetime
from jaiv.config import asegurar_estado, escribir_estado
from jaiv.uso import ESTADO
# jaiv:fin
# ───────────── panel: una tarjeta por agente, todas las sesiones de Claude ─────────────
import collections, select, shutil, signal, termios, textwrap, threading, tty, unicodedata

CARD_H = 11       # alto de tarjeta normal con bordes (9 líneas de contenido)
CARD_H_MINI = 5   # modo compacto (3 líneas de contenido)
CARD_MIN_W = 50
CARD_MIN_W_MINI = 40
SANGRIA = 5       # columnas por nivel del árbol de familias (" ├─▶ ")
REFRESCO_S = 2    # cada cuánto se releen los transcripts
TICK_S = 0.25     # cada cuánto se redibuja (spinner y parpadeo)
CTX_ALTO = 0.8    # sobre esto, la tarjeta pide compactar
FAMILIA_COLORES = ["38;5;39", "38;5;208", "38;5;170", "38;5;114", "38;5;220", "38;5;45", "38;5;203", "38;5;141"]
# la palabra en posición de comando (no dentro de un mensaje, una ruta o un nombre de script)
ESPERA_LARGA = re.compile(r"(?:^|[;&|(\n]|\b(?:do|then|else)\s)\s*(?:watch|sleep|until|wait)(?=[\s;)]|$)"
                          r"|\bgh\s+(?:run\s+watch\b|pr\s+checks\b[^;&|\n]*--watch\b)")
SONDEO_S = 60        # un comando que declara más de esto, o que tardó más, repetido sin errores es un sondeo
ERROR_ATENCION_S = 900  # un turno que terminó en error de API pide atención este rato
ESPERA_MAX_S = 1200  # 2× el tiempo máximo de Bash: más allá, ni una espera explica el silencio
TERMINADAS_VISIBLES = 4  # agrupado por estado, las terminadas muestran estas y un «… N más»
AGRUPADOS = ("", "estado", "directorio")  # tecla d: sin agrupar → por estado → por carpeta
TOKENS_PRESUPUESTO_S = 0.2  # tiempo por cuadro para leer transcripts de las últimas 24 h al abrir la vista cuentas
LLENA_MAX_TURNOS = 30  # más lejos que esto, decir «se llena en ~N turnos» es ruido
ORQ_AMBAR = 60       # % de los tokens de una familia que, gastado por su orquestador, se marca ámbar
ESPERA_HUMANA_MAX_S = 2 * 3600  # una espera humana más larga que esto (la noche, un fin de semana) no se acumula
TOK_FRANJA_S = 300   # los tokens se guardan por franjas de 5 min: alcanza para sumar «las últimas 24 h»
MODOS_QUE_PREGUNTAN = ("default", "acceptEdits", "plan")  # en bypass nunca hay diálogo de permiso
# entradas "user" que no son un pedido escrito pero ponen al modelo a trabajar
DESPIERTAN = ("<task-notification>", "<command-message>", "<bash-input>", "<ci-monitor-event>", "<system-reminder>")
BG_LANZADA = re.compile(r"Command running in background with ID: (\w+)\.")  # inicio del resultado de Bash
# Ventana de contexto: lo que ve compactarse el panel (ventanas.json), si no lo declarado en [ventanas], si no esta tabla de
# modelos medidos (transcripts reales al 2026-12-10: los opus/fable/sonnet 5 y opus-4-7/4-8 pasan de 700k; opus-4-6 no pasa de ~200k)
# y, para el resto, un default conservador que nunca queda por debajo del contexto ya visto.
VENTANAS = {**dict.fromkeys(("opus-5-5", "opus-5", "opus-4-8", "opus-4-7", "fable-5", "fable-5-1", "sonnet-5-5", "sonnet-5"), 1_000_000),
            "opus-4-6": 200_000}
VENTANA_GRANDE = 1_000_000  # un modelo con más contexto que su ventana estimada tiene la grande
VENTANA_DEFECTO = 200_000
VENTANAS_CONFIG = {}    # [ventanas] de config.toml: modelo (sin «claude-») → tokens; lo fija setup()
VENTANA_COSTO_S = 600   # el gasto por hora de la cabecera mira esto hacia atrás
VENTANA_CTX_S = 600     # y la velocidad del contexto (ctx/min) también
THRASH_S = 900          # dos compactaciones con menos que esto entre sí: compact thrashing
CACHE_BAJO = 0.5        # con menos de esto de caché leída (sobre leída + creada) la sesión la recrea cada turno
CACHE_MIN_USOS = 4      # y desde cuántas respuestas con usage se atreve a decirlo
PERMISO_MIN_S = 60      # una herramienta de las que piden permiso que tarda más que esto, sin máximo declarado, esperó uno
VEL_MAX_MIN = 60        # más lejos que esto, «compacta en ~N min» es ruido
FRICCION_DENEGADO = 3   # peso de un permiso denegado en la fricción; una pregunta o un error pesan 1
DENEGADO = re.compile(r"The user doesn't want to (?:proceed|take this action)|Permission (?:to use \S+|for this \w+) (?:has been|was) denied"
                      r"|Auto mode could not evaluate this action and is blocking it")  # tú, el clasificador de auto mode o el safety check
# [umbrales]: nombre → (constante de módulo con el default, cómo debe ser el valor, texto de qué se espera)
_numero = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
UMBRALES_DEF = {
    "loop_min": ("LOOP_MIN", lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 2, "cfg.q_entero2"),
    "ctx_alto": ("CTX_ALTO", lambda v: _numero(v) and 0 < v <= 1, "cfg.q_fraccion"),
    "stall_s": ("STALL_S", lambda v: _numero(v) and v > 0, "cfg.q_positivo"),
    "terminada_gris_s": ("TERMINADA_GRIS_S", lambda v: _numero(v) and v > 0, "cfg.q_positivo"),
    "terminada_pliega_s": ("TERMINADA_PLIEGA_S", lambda v: _numero(v) and v > 0, "cfg.q_positivo"),
    "ventana_costo_s": ("VENTANA_COSTO_S", lambda v: _numero(v) and v > 0, "cfg.q_positivo"),
    "ventana_ctx_s": ("VENTANA_CTX_S", lambda v: _numero(v) and v > 0, "cfg.q_positivo"),
    "thrash_s": ("THRASH_S", lambda v: _numero(v) and v > 0, "cfg.q_positivo"),
    "cache_bajo": ("CACHE_BAJO", lambda v: _numero(v) and 0 < v <= 1, "cfg.q_fraccion"),
}
UMBRALES = {}  # cuenta (None: todas) → {umbral: valor}; lo fija setup() desde [umbrales] y [[cuenta]] umbrales

MODO_CORTO = {"bypassPermissions": "bypass", "acceptEdits": "acceptEdits", "plan": "plan", "auto": "auto", "default": "default"}
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
RUIDO = "No response requested."  # respuesta de relleno del harness: no es un paso
BLOQUES = "▁▂▃▄▅▆▇█"
CLAUDE_PROBADO = "2.1.337"  # la versión de Claude Code más nueva contra la que se comprobaron los formatos que lee jAIv
EDITA = ("Edit", "Write", "MultiEdit", "NotebookEdit")
# estado visual → (glifo, color, peso). Cada estado lo dice con las tres cosas, así que el glifo basta sin color (NO_COLOR) o sin
# distinguir colores, y dos estados nunca comparten glifo. Peso: "1" negrita, "2" atenuado, "" normal. «trabajando» es el spinner.
ESTILOS = {
    "necesita": ("?", "33", "1"), "alarma": ("!", "31", "1"), "fallida": ("✗", "31", "1"),
    "trabajando": (None, "36", ""), "esperando": ("◑", "36", ""), "espera": ("○", "35", "2"),
    "terminada": ("✓", "32", ""), "detenida": ("■", "90", ""), "durmiendo": ("☾", "36", "2"), "quieta": ("·", "90", "2"),
}
TERMINADA_GRIS_S = 300    # una terminada pasa de verde a gris tras esto
TERMINADA_PLIEGA_S = 900  # y tras esto se pliega en «… N terminadas» (sin mover a las demás)
DESTELLO_S = 1.5          # una tarjeta que cambia de estado destella este rato
PARPADEO_S = 1.0          # el borde de las que te necesitan alterna cada tanto
TEMAS = {  # [panel] tema; código SGR → su reemplazo. «oscuro» es la paleta de siempre
    "claro": {"37": "30", "90": "38;5;242", "2;90": "38;5;245", "97": "30", "1;97": "1;30", "33": "38;5;130", "1;33": "1;38;5;130",
              "36": "38;5;25", "1;36": "1;38;5;25", "2;36": "2;38;5;25", "35": "38;5;90", "2;35": "2;38;5;90",
              "32": "38;5;28", "1;32": "1;38;5;28"},
    "contraste": {"90": "37", "2;90": "37", "2;35": "1;95", "35": "1;95", "2;36": "1;96", "36": "1;96", "33": "1;93",
                  "32": "1;92", "31": "1;91", "34": "1;94"},
}


def ts_epoch(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return 0.0


def miles(n):
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e3 else str(n)


def ventana_txt(n, estimada=True):
    """La ventana de contexto es una estimación por modelo: ≈1M, ≈200k; sin «≈» si la declaraste en [ventanas]."""
    return ("≈" if estimada else "") + miles(n).replace(".0M", "M")


def umbral(nombre, cuenta=None):
    """Un umbral: el de la cuenta, si lo tiene en su config; si no el global de [umbrales] y si no el de siempre."""
    for tabla in (UMBRALES.get(cuenta), UMBRALES.get(None)):
        if tabla and nombre in tabla:
            return tabla[nombre]
    return globals()[UMBRALES_DEF[nombre][0]]


def ventana_mayor(nombre):
    """El mayor valor de ese umbral entre el global y los de las cuentas: lo que hay que recordar para servir a cualquiera."""
    return max([umbral(nombre), *(t_[nombre] for t_ in UMBRALES.values() if nombre in t_)])


def minutos_txt(n):
    """Minutos de aquí a algo, a ojo: «<1» o «~8»."""
    return "<1" if n < 0.5 else f"~{round(n)}"


def dur(seg):
    seg = int(max(0, seg))
    return f"{seg}s" if seg < 60 else f"{seg // 60}m" if seg < 3600 else f"{seg // 3600}h{seg % 3600 // 60:02d}"


def sparkline(tiempos, ahora, minutos=10):
    """Actividad por minuto de los últimos `minutos` (más reciente a la derecha)."""
    cubos = [0] * minutos
    for t in tiempos:
        i = int((ahora - t) // 60)
        if 0 <= i < minutos:
            cubos[minutos - 1 - i] += 1
    top = max(cubos) or 1
    return "".join(" " if n == 0 else BLOQUES[min(7, (n * 8 - 1) // top)] for n in cubos)


_ventanas = {}  # ruta de ventanas.json → (cuándo se leyó, datos): se relee cada 5 s por si otro jAIv aprendió algo


def ventanas_vistas():
    """modelo → el mayor contexto en que se disparó una compactación automática (ESTADO/ventanas.json): la ventana real
    que el modelo mostró, en vez de la tabla fija."""
    ruta, ahora = ESTADO / "ventanas.json", time.time()
    leida = _ventanas.get(ruta)
    if leida is None or ahora - leida[0] > 5:
        try:
            crudo = json.loads(ruta.read_text())
        except (OSError, ValueError):
            crudo = {}
        datos = {k: v for k, v in crudo.items() if isinstance(v, int) and not isinstance(v, bool) and v > 0} if isinstance(crudo, dict) else {}
        leida = _ventanas[ruta] = (ahora, datos)
    return leida[1]


def anota_ventana(modelo, pre):
    """Una compactación automática con `pre` tokens: si es más de lo visto de ese modelo, lo guarda."""
    datos = ventanas_vistas()
    if modelo == "?" or datos.get(modelo, 0) >= pre:
        return
    datos = {**datos, modelo: pre}
    _ventanas[ESTADO / "ventanas.json"] = (time.time(), datos)
    try:
        asegurar_estado()
        nuevo = ESTADO / f"ventanas.json.{os.getpid()}"
        escribir_estado(nuevo, json.dumps(datos))
        os.replace(nuevo, ESTADO / "ventanas.json")
    except OSError:
        pass  # sin dónde escribir se pierde lo aprendido, no el panel


