# jaiv:solo-fuente
# tarjetas, filtros, órdenes, vistas y severidad de los avisos
import re, time
from pathlib import Path
from jaiv import c
from jaiv.textos import TEXTOS, t
from jaiv.comun import FAMILIA_COLORES
from jaiv.ui import ajustar, ancho, est_ui
# jaiv:fin
def color_familia(raiz):
    try:
        n = int(raiz[:8], 16)
    except ValueError:
        n = sum(map(ord, raiz))
    return FAMILIA_COLORES[n % len(FAMILIA_COLORES)]


def barra(frac, w):
    llenos = max(0, min(w, round(frac * w)))
    return "█" * llenos + "░" * (w - llenos)


PREFIJO_BRIEF = re.compile(r"^\s*(?:(?:TAREA|Tarea)\b[^:\n]{0,40}:\s*|Eres (?:el|la|un|una)\s+)")


def titulo_de(it):
    t = titulo_local(it)
    return f"{it['maquina']}: {t}" if it.get("maquina") else t


def titulo_local(it):
    """Nombre legible: ai-title; si no, la descripción del subagente; si no, el primer pedido sin prefijos de brief; y solo
    sin nada de eso el name del agent view (autogenerado: <carpeta>-<2 hex>)."""
    s = it["s"]
    if it.get("alias"):  # el nombre que le pusiste solo en jAIv
        return it["alias"]
    if s.titulo:
        return s.titulo
    if it.get("desc"):
        return it["desc"]
    t = s.primer or s.input or ""
    for _ in range(3):
        t = PREFIJO_BRIEF.sub("", t, count=1)
    t = re.split(r"\.\s|\n", t.strip(), maxsplit=1)[0].strip().rstrip(".")
    return t or it.get("nombre") or it.get("sid", "?")[:8]


def repo_de(cwd):
    p = Path(cwd)
    return p.parent.name[:-3] if p.parent.name.endswith(".wt") else p.name


def segundos_hasta(reset, ahora):
    """'Dec 9 10:59pm' o 'Dec 9 11pm' (hora local) → segundos que faltan, o None si no se entiende."""
    anio = time.localtime(ahora).tm_year
    for fmt in ("%b %d %I:%M%p %Y", "%b %d %I%p %Y"):
        try:
            t = time.mktime(time.strptime(f"{reset} {anio}", fmt))
        except ValueError:
            continue
        if t < ahora - 86400:  # cruzó el año
            t = time.mktime(time.strptime(f"{reset} {anio + 1}", fmt))
        return max(0, t - ahora)
    return None


def reinicio_epoch(reset, ts):
    """Cuándo es el reinicio que /usage dijo en el instante ts («Dec 9 10:59pm», «Dec 9 11pm» o solo «6pm»), o None."""
    anio = time.localtime(ts).tm_year
    for fmt in ("%b %d %I:%M%p %Y", "%b %d %I%p %Y"):
        try:
            t = time.mktime(time.strptime(f"{reset} {anio}", fmt))
        except ValueError:
            continue
        return t if t >= ts - 86400 else time.mktime(time.strptime(f"{reset} {anio + 1}", fmt))
    for fmt in ("%I:%M%p", "%I%p"):
        try:
            h = time.strptime(reset, fmt)
        except ValueError:
            continue
        d = time.localtime(ts)
        t = time.mktime((d.tm_year, d.tm_mon, d.tm_mday, h.tm_hour, h.tm_min, 0, 0, 0, -1))
        return t if t >= ts else t + 86400
    return None


def marca_cuenta(x):
    return c("7;" + x["color"], f" {x['letra']} ")


PROVEEDOR_BASE = "anthropic"
# glifo de texto y color de cada proveedor (no sus logos: son marcas registradas); uno desconocido lleva el genérico
MARCAS_PROVEEDOR = {"anthropic": ("✻", "38;5;173")}
MARCA_GENERICA = ("●", "0")


def plan_legible(x):
    """El planDisplayName tal cual, si es un texto imprimible; si no, "" (nada inventado, nada que mande secuencias a la terminal)."""
    plan = x["plan"].strip() if isinstance(x["plan"], str) else ""
    return plan if plan.isprintable() else ""


def plan_visible(x):
    """«Claude Ultra» para el encabezado de cuentas; "" si no hay un plan legible."""
    plan = plan_legible(x)
    return f"Claude {plan}" if plan and x["proveedor"] == PROVEEDOR_BASE and not plan.startswith("Claude") else plan


def tarjeta(w, h, color, titulo, marca, lineas, seleccionada, parpadeo, derecha="", cuenta=None):
    iw = w - 4
    borde = "1;97" if seleccionada else ("7;" + color if parpadeo else color)
    der = f" {derecha} " if derecha and ancho(derecha) < w // 2 else ""
    sello = 3 if cuenta else 0
    t = ajustar(titulo, w - 8 - ancho(der) - sello).rstrip()
    tit = c("7;1", " " + t + " ") if seleccionada else c("1", " " + t + " ")
    relleno = w - 5 - ancho(t) - ancho(der) - sello  # ╭ + marca + ' t ' + relleno + ' der ' + ╮ = w
    filas = [c(borde, "╭") + (marca or c(borde, "─")) + tit + c(borde, "─" * max(0, relleno)) + c("90", der) + (marca_cuenta(cuenta) if cuenta else "") + c(borde, "╮")]
    for ln, col in lineas[: h - 2]:
        if "\t" in ln:  # izquierda\tderecha: la derecha va pegada al borde
            izq, dch = ln.split("\t", 1)
            cuerpo = ajustar(izq, iw - ancho(dch) - 1) + " " + dch if ancho(dch) < iw // 2 else ajustar(izq, iw)
            filas.append(c(borde, "│") + " " + c(col, cuerpo) + " " + c(borde, "│"))
            continue
        filas.append(c(borde, "│") + " " + c(col, ajustar(ln, iw)) + " " + c(borde, "│"))
    while len(filas) < h - 1:
        filas.append(c(borde, "│") + " " * (iw + 2) + c(borde, "│"))
    filas.append(c(borde, "╰" + "─" * (w - 2) + "╯"))
    return filas


def nom(nombre):
    """El nombre interno (de vista, filtro u orden) en el idioma elegido."""
    return t("nom.cuenta_x", x=nombre.removeprefix("cuenta ")) if nombre.startswith("cuenta ") else t("nom." + nombre.replace(" ", "_"))


GRUPO_NOMBRE = {0: "atención", 1: "trabajando", 2: "tu input", 3: "terminado", 4: "quieto"}
PREFIJO_BUSQUEDA = re.compile(r"(?:^|(?<=\s))([asno]):(\S+)", re.I)


def busqueda_con_prefijos(q):
    """«a:cuenta s:estado n:nombre o:origen texto» → ({prefijo: valor}, texto suelto). Un prefijo repetido deja el último."""
    prefijos = {m_[1].lower(): m_[2].lower() for m_ in PREFIJO_BUSQUEDA.finditer(q)}
    return prefijos, " ".join(PREFIJO_BUSQUEDA.sub("", q).split()).lower() if prefijos else q.lower()


def coincide(it, prefijos, resto):
    """a: cuenta · s: estado (o el nombre de su grupo) · n: nombre (o id) · o: origen (carpeta, rama, tipo); el resto, como siempre."""
    s = it["s"]
    campos = {"a": it["cuenta"], "s": f"{it['est']} {est_ui(it['est'])} {GRUPO_NOMBRE.get(it['grupo'], '')} {t('grupo_nom.' + str(it['grupo']))}", "n": f"{titulo_de(it)} {it['sid']}",
              "o": f"{s.cwd} {s.rama} {it['tipo']}"}
    if any(v not in campos[k].lower() for k, v in prefijos.items()):
        return False
    return not resto or resto in " ".join((it["sid"], s.titulo, s.cwd, s.rama, it["tipo"], it["desc"], s.input, it.get("alias", ""))).lower()


FILTROS = [
    ("todos", lambda it: True),
    ("atención", lambda it: it["grupo"] == 0),
    ("activos", lambda it: it["grupo"] in (0, 1)),
]  # Panel.filtros() suma uno por cuenta
ORDENES = [
    ("lanzamiento", lambda it: (it["nace"], it["sid"])),  # el de salida: nada se reordena al cambiar de estado
    ("estado", lambda it: (it["grupo"], -it["s"].mtime)),
    ("costo", lambda it: -(it["s"].costo or 0)),
    ("contexto", lambda it: -it["s"].frac_ctx),
    ("recientes", lambda it: -it["s"].mtime),
    ("más largas", lambda it: it["s"].inicio or 9e12),
]
ORDEN_ESTADO = next(i for i, (n, _) in enumerate(ORDENES) if n == "estado")
VISTAS = ["tarjetas", "mapa", "carriles", "prs", "actividad", "cuentas", "árbol", "avisos"]
NAVEGABLES = ("tarjetas", "mapa", "carriles", "prs")
SALTABLES = ("tarjetas", "mapa", "carriles")  # vistas con etiquetas de salto (tecla ;)
LETRAS = "abcdefghijklmnopqrstuvwxyz"
AVISO_MOUSE_S = 30
BOTONES = [("bt.detalle", "\r"), ("bt.m", "m"), ("bt.l", "l"), ("bt.p", "p"), ("bt.n", "n"), ("bt.salto", ";"), ("bt.ayuda", "?"), ("bt.q", "q")]
AYUDA = [(f"ay.k{i}", f"ay.d{i}") for i in range(19)]
BOTONES_DETALLE = [("bd.volver", "\r"), ("bd.pestana", "\t"), ("bd.subir", "\x1b[A"), ("bd.bajar", "\x1b[B"),
                   ("bd.r", "r"), ("bd.x", "x"), ("bd.c", "c"), ("bd.q", "q")]
ZOOMS = ((30, 5, "30 min"), (120, 15, "2 h"), (480, 60, "8 h"))  # carriles: (minutos, marca del eje cada, nombre)
DIA = (1440, 180, "día")  # la tecla D de carriles: la jornada entera, con cada familia junta
NOCHE = (22, 7)  # carriles: el horario nocturno (hora local, fijo) que se sombrea: desde las 22:00 hasta las 07:00
LATERAL_MIN_W, LATERAL_W = 160, 40  # detalle: con tantas columnas, las tarjetas compactas en una columna a la derecha
_sev = lambda *ks: "|".join(re.escape(TEXTOS[l][k]) for l in TEXTOS for k in ks)  # los avisos salen en el idioma elegido: valen los dos
SEVERIDAD_MEDIA = re.compile(rf"(?:: (?:{_sev('motivo.loop', 'motivo.compactar', 'alarma.colgado', 'alarma.sin_guard')}|{_sev('est.api')}.*))$"
                             rf"|^(?:{_sev('sev.cuenta', 'sev.memoria')}) ")
SEVERIDAD_GLIFO = {2: ("♪ ", "1;33"), 1: ("▲ ", "33"), 0: ("  ", "0")}


def severidad(msg, sonido):
    """2 alta (suena: lo que te necesita, cuenta agotada, memoria crítica) · 1 media (salud, uso al 90 %, memoria) · 0 baja."""
    return 2 if sonido else 1 if SEVERIDAD_MEDIA.search(msg) else 0
TABS = ["pasos", "turnos", "conversación", "prompt", "comando", "razonamiento"]  # la última, solo si hay texto
