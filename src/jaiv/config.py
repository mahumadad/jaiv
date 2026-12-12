# jaiv:solo-fuente
# config.toml, cuentas descubiertas, setup() y la escritura de ESTADO
import json, os, re, shlex, shutil, subprocess, time
from pathlib import Path
from jaiv import CONFIG, HISTORIAL_DIAS, HOME, MAQUINA_CADA_S, PALETA, RESPONDER, RUNS, SOLO_LECTURA, tomllib
from jaiv.textos import IDIOMAS, t
from jaiv.comun import TEMAS, UMBRALES_DEF
from jaiv.tarjetas import LETRAS, PROVEEDOR_BASE
from jaiv.uso import ESTADO, USO_CADA_S
from jaiv.prs import CLAUDE_ARGS
from jaiv.procesos import Foto
# jaiv:fin
def oauth_de(carpeta):
    """oauthAccount de una carpeta de config; la de ~/.claude vive en ~/.claude.json."""
    f = HOME / ".claude.json" if carpeta == HOME / ".claude" else carpeta / ".claude.json"
    try:
        o = json.loads(f.read_text()).get("oauthAccount")
    except (OSError, ValueError, AttributeError):
        return {}
    return o if isinstance(o, dict) else {}


def asegurar_estado():
    """ESTADO con permisos 0700 (ahí van logs de ssh, eventos, resúmenes): se crea así y, si ya existía abierto, se corrige."""
    ESTADO.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(ESTADO, 0o700)


def abrir_estado(ruta, modo="w"):
    """open() de un archivo de ESTADO con permisos 0600, también si ya existía con otros ("w" trunca, "a" agrega)."""
    f = os.fdopen(os.open(ruta, os.O_WRONLY | os.O_CREAT | (os.O_APPEND if modo == "a" else os.O_TRUNC), 0o600), modo)
    os.fchmod(f.fileno(), 0o600)
    return f


def escribir_estado(ruta, texto_):
    with abrir_estado(ruta) as f:
        f.write(texto_)


def cuentas(lista):
    """accountUuid → nombre. Recuerda en qué carpeta se vio cada uuid: tras un /login las sesiones viejas siguen."""
    try:
        historia = json.loads((ESTADO / "cuentas.json").read_text())
    except (OSError, ValueError):
        historia = {}
    historia = {u: d for u, d in historia.items() if isinstance(d, str)} if isinstance(historia, dict) else {}
    ahora = {}
    for x in lista:
        uuid_ = oauth_de(x["dir"]).get("accountUuid")
        if uuid_ and isinstance(uuid_, str):
            ahora[uuid_] = str(x["dir"])
    if any(historia.get(u) != d for u, d in ahora.items()):
        try:
            asegurar_estado()
            escribir_estado(ESTADO / "cuentas.json", json.dumps(historia | ahora))
        except OSError:
            pass
    nombres = {str(x["dir"]): x["nombre"] for x in lista}
    return {u: nombres[d] for u, d in (historia | ahora).items() if d in nombres}


def procesos_con_entorno():
    """Líneas de ps con los argumentos y, detrás, el entorno de cada proceso."""
    entornos = Foto.actual.con_entorno() if Foto.actual else {}
    if entornos:  # en pleno refresco, de la foto que comparte con las demás
        return "".join(f"{resto}\n" for resto in entornos.values())
    try:
        return subprocess.run(["ps", "-axEww", "-o", "args="], capture_output=True, text=True, errors="replace").stdout
    except OSError:
        return ""


def entorno_de_claudes(texto_ps, procesos, lista):
    """[(argumentos, ¿se ve su entorno?, nombre de su cuenta o None)] de los claude de `procesos` según `ps -E`. Del entorno
    de cada proceso solo queda el nombre de la cuenta que dice su CLAUDE_CONFIG_DIR (sin la variable, la de ~/.claude): ni el
    valor crudo ni el resto (secretos incluidos) se guardan en ninguna parte, tampoco si el corte entre variables falla."""
    claudes = {ln.strip() for ln in procesos.splitlines() if CLAUDE_ARGS.match(ln.strip())}
    por_carpeta = {x["dir"].resolve(): x["nombre"] for x in reversed(lista)}  # con una carpeta compartida gana la primera cuenta
    por_defecto = next((x["nombre"] for x in lista if x["dir"] == HOME / ".claude"), None)
    vistos = []
    for ln in texto_ps.splitlines():
        args = ln.strip()
        for a in claudes:
            if args.startswith(a + " "):
                entorno = args[len(a):]
                valores = re.findall(r"(?:^| )CLAUDE_CONFIG_DIR=(.*?)(?= \S*=|$)", entorno)  # la siguiente variable puede no ser un identificador
                valor = valores[-1] if valores else ""
                vistos.append((a, " HOME=" in entorno, por_carpeta.get(Path(valor).resolve()) if valor else por_defecto))
    return vistos


def ruta_config():
    return CONFIG if tomllib else CONFIG.with_suffix(".json")


def expandir(ruta):
    return HOME / ruta[2:] if ruta.startswith("~/") else Path(ruta)


def corta_home(ruta):
    return f"~/{ruta.relative_to(HOME)}" if ruta.is_relative_to(HOME) else str(ruta)


def ejecutable(nombre):
    """Ruta del comando, o None si no está."""
    respaldo = HOME / ".local/bin" / nombre  # con un PATH mínimo (launchd) igual se encuentra
    return shutil.which(nombre) or (str(respaldo) if respaldo.exists() else None)


def carpetas_detectadas():
    """~/.claude, las ~/.claude* con sesión iniciada y las CLAUDE_CONFIG_DIR de los claude vivos."""
    por_defecto = HOME / ".claude"
    dirs = [por_defecto] if por_defecto.is_dir() or (HOME / ".claude.json").exists() else []
    candidatas = sorted(HOME.glob(".claude*"))
    for ln in procesos_con_entorno().splitlines():
        if CLAUDE_ARGS.match(ln.strip()):
            valores = re.findall(r" CLAUDE_CONFIG_DIR=(.*?)(?= [A-Za-z_][A-Za-z0-9_]*=|$)", ln)
            candidatas += [Path(valores[-1])] if valores else []
    vistas = {d.resolve() for d in dirs}
    for d in candidatas:
        if d.is_dir() and d != por_defecto and d.resolve() not in vistas and oauth_de(d):
            vistas.add(d.resolve())
            dirs.append(d)
    return dirs


def nombre_auto(d):
    return "principal" if d == HOME / ".claude" else d.name.removeprefix(".claude").lstrip("-_.") or d.name


def comando_auto(d):
    """claude para ~/.claude y claude<x> para ~/.claude<x>."""
    if d.parent != HOME or not d.name.startswith(".claude"):
        return None
    return "claude" + d.name.removeprefix(".claude")


def leer_config():
    f = ruta_config()
    try:
        texto_ = f.read_text()
    except (FileNotFoundError, NotADirectoryError):  # sin archivo (o su carpeta es un archivo): no hay config
        return {}, ""
    except OSError as error:  # existe pero no se lee (permisos): igual que una config rota, las acciones quedan apagadas
        return {"acciones": {"activas": False}}, t("cfg.no_leida", f=f, error=error) + " " + t("cfg.acciones_apagadas")
    try:
        d = tomllib.loads(texto_) if tomllib else json.loads(texto_)
    except ValueError as error:  # ilegible: no se sabe qué decía, así que las acciones quedan apagadas
        return {"acciones": {"activas": False}}, t("cfg.no_leida", f=f, error=error) + " " + t("cfg.acciones_apagadas")
    try:
        validar_config(d)
    except (ValueError, AttributeError, TypeError) as error:
        # el resto se descarta; «no mostrar el costo» no puede deshacerse por un error en otra parte y las acciones fallan
        # cerradas: solo siguen encendidas si el propio archivo dice [acciones] activas = true
        costo_apagado = isinstance(d, dict) and isinstance(d.get("costo"), dict) and d["costo"].get("mostrar") is False
        activas = isinstance(d, dict) and isinstance(d.get("acciones"), dict) and d["acciones"].get("activas") is True
        return ({"costo": {"mostrar": False}} if costo_apagado else {}) | {"acciones": {"activas": activas}}, \
            t("cfg.no_leida", f=f, error=error) + ("" if activas else " " + t("cfg.acciones_apagadas"))
    return d, ""


def nombre_maquina(x):
    """El nombre de una [[maquina]]: el que le pones o el host de su ssh."""
    return x.get("nombre") or x["ssh"].strip().rpartition("@")[2]


def maquinas_de(conf):
    """Las [[maquina]] bien escritas y un aviso por cada una que se ignora: una máquina mal escrita no tumba la config."""
    crudas = conf.get("maquina", [])
    if not isinstance(crudas, list):
        return [], [t("cfg.maquina_lista")]
    lista, avisos, nombres = [], [], set()
    for i, x in enumerate(crudas, 1):
        try:
            if not isinstance(x, dict):
                raise ValueError(t("cfg.no_tabla"))
            if not (isinstance(x.get("ssh"), str) and x["ssh"].strip()):
                raise ValueError(t("cfg.maquina_ssh"))
            if "nombre" in x and not isinstance(x["nombre"], str):
                raise ValueError(t("cfg.nombre_texto"))
            cada = x.get("cada_s", MAQUINA_CADA_S)
            if not (isinstance(cada, (int, float)) and not isinstance(cada, bool) and cada > 0):
                raise ValueError(t("cfg.cada_s"))
            if nombre_maquina(x) in nombres:
                raise ValueError(t("cfg.nombre_repetido", x=nombre_maquina(x)))
        except ValueError as error:
            avisos.append(t("cfg.maquina_ignorada", i=i, error=error))
        else:
            nombres.add(nombre_maquina(x))
            lista.append({"nombre": nombre_maquina(x), "ssh": x["ssh"].strip(), "cada_s": cada})
    return lista, avisos


def validar_config(d):
    """ValueError si una clave que jAIv usa trae un tipo que no puede usar."""
    texto_ = lambda v: isinstance(v, str)
    lista_ = lambda v: isinstance(v, list) and all(isinstance(a, str) for a in v)
    for x in d.get("cuenta", []):
        if not texto_(x.get("config_dir")):
            raise ValueError(t("cfg.cuenta_dir"))
        for k in ("nombre", "alias", "color", "proveedor"):
            if k in x and not texto_(x[k]):
                raise ValueError(t("cfg.cuenta_texto", k=k))
        comando = x.get("comando")
        if comando is not None and not (lista_(comando) or texto_(comando) and shlex.split(comando) is not None):  # split: comilla sin cerrar
            raise ValueError(t("cfg.comando"))
    seccion = lambda k: d.get(k) if isinstance(d.get(k), dict) else {}
    cada, registro, responder, cola = seccion("uso").get("cada_s"), seccion("delegador").get("registro"), \
        seccion("delegador").get("responder"), seccion("memoria").get("cola")
    cuenta_r, activo_r, tema = seccion("resumen").get("cuenta"), seccion("resumen").get("activo"), seccion("panel").get("tema")
    mostrar_costo, acciones_activas = seccion("costo").get("mostrar"), seccion("acciones").get("activas")
    hist_activo, hist_dias = seccion("historial").get("activo"), seccion("historial").get("dias")
    for ok, que in ((cada is None or isinstance(cada, (int, float)) and not isinstance(cada, bool), t("cfg.uso_cada")),
                    (registro is None or texto_(registro), t("cfg.registro")),
                    (responder is None or lista_(responder), t("cfg.responder")),
                    (cola is None or lista_(cola), t("cfg.cola")),
                    (cuenta_r is None or texto_(cuenta_r), t("cfg.resumen_cuenta")),
                    (activo_r is None or isinstance(activo_r, bool), t("cfg.resumen_activo")),
                    (tema is None or texto_(tema), t("cfg.tema_texto")),
                    (mostrar_costo is None or isinstance(mostrar_costo, bool), t("cfg.costo_mostrar")),
                    (isinstance(d.get("acciones", {}), dict) and (acciones_activas is None or isinstance(acciones_activas, bool)),
                     t("cfg.acciones_activas")),
                    (hist_activo is None or isinstance(hist_activo, bool), t("cfg.historial_activo")),
                    (hist_dias is None or isinstance(hist_dias, int) and not isinstance(hist_dias, bool) and hist_dias > 0,
                     t("cfg.historial_dias"))):
        if not ok:
            raise ValueError(que)


def umbrales_validos(tabla, donde, global_):
    """(los umbrales bien escritos de esa tabla, un aviso por cada uno que no): uno malo no tumba a los demás."""
    if not isinstance(tabla, dict):
        return {}, [t("cfg.umbral_tabla", donde=donde)]
    buenos, avisos = {}, []
    for k, v in tabla.items():
        if k not in UMBRALES_DEF:
            avisos.append(t("cfg.umbral_desconocido", donde=donde, k=k))
        elif k == "ventana_costo_s" and not global_:  # la cabecera junta todas las cuentas
            avisos.append(t("cfg.umbral_global", donde=donde, k=k))
        elif not UMBRALES_DEF[k][1](v):
            avisos.append(t("cfg.umbral_invalido", donde=donde, k=k, que=t(UMBRALES_DEF[k][2])))
        else:
            buenos[k] = v
    return buenos, avisos


def ventanas_validas(tabla):
    """([ventanas] → {modelo sin «claude-»: tokens}, un aviso por cada modelo mal escrito)."""
    if not isinstance(tabla, dict):
        return {}, [t("cfg.ventanas_tabla")]
    buenas, avisos = {}, []
    for k, v in tabla.items():
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            buenas[k.removeprefix("claude-")] = v
        else:
            avisos.append(t("cfg.ventana_invalida", k=k))
    return buenas, avisos


def historial_de(conf):
    """[historial] de una config ya validada: apagado y 90 días de retención si no dice otra cosa."""
    h = conf.get("historial") if isinstance(conf.get("historial"), dict) else {}
    return {"activo": h.get("activo", False), "dias": h.get("dias", HISTORIAL_DIAS)}


def fijar_idioma(conf):
    global IDIOMA
    IDIOMA = conf.get("idioma") if conf.get("idioma") in IDIOMAS else None


def setup():
    """Cuentas, carpetas y ajustes: lo que dice la config y, para lo que no diga, lo que se detecta."""
    global _PROYECTOS, _REGISTROS, TEMA, UMBRALES, VENTANAS_CONFIG, COSTO_MOSTRAR
    conf, error = leer_config()
    fijar_idioma(conf)  # uno inválido se avisa abajo y se usa LANG
    declaradas = conf.get("cuenta") or [{"config_dir": str(d)} for d in carpetas_detectadas()]
    lista, nombres, letras, umbrales_cuenta = [], set(), set(), {}
    for i, x in enumerate(declaradas):
        d = expandir(x["config_dir"])
        nombre = base = str(x.get("alias") or x.get("nombre") or "").rstrip("?") or nombre_auto(d)  # «?» marca lo inferido
        n = 1
        while nombre in nombres:
            n += 1
            nombre = f"{base}-{n}"
        nombres.add(nombre)
        if "umbrales" in x:
            umbrales_cuenta[nombre] = x["umbrales"]
        letra = next((ch for ch in [*nombre.upper(), *"0123456789", *LETRAS.upper()] if ch.isalnum() and ch not in letras), "+")
        letras.add(letra)
        comando, falta = x.get("comando"), None
        if isinstance(comando, str):
            comando = shlex.split(comando)
        elif not comando:
            auto = comando_auto(d)
            comando = [auto] if auto and ejecutable(auto) else None
            falta = None if comando else auto
        color = list(PALETA)[i % len(PALETA)]
        color = x.get("color") if x.get("color") in PALETA else color
        lista.append({"nombre": nombre, "dir": d, "comando": comando, "falta": falta, "color": PALETA[color],
                      "color_nombre": color, "letra": letra, "plan": oauth_de(d).get("planDisplayName") or "",
                      "proveedor": x.get("proveedor") or PROVEEDOR_BASE})
    seccion = lambda k: conf.get(k) if isinstance(conf.get(k), dict) else {}
    uso, deleg, avisos, memoria, resumen, panel_ = (seccion(k) for k in ("uso", "delegador", "avisos", "memoria", "resumen", "panel"))
    tema = panel_.get("tema")
    COSTO_MOSTRAR = seccion("costo").get("mostrar", True)
    if tema in (None, "oscuro") or tema in TEMAS:
        TEMA = TEMAS.get(tema, {})
    else:
        TEMA = {}
    registro = deleg.get("registro")
    registros_ = [expandir(registro)] if registro else \
        list(dict.fromkeys((x["dir"] / "runs").resolve() for x in lista if (x["dir"] / "runs/padres.tsv").exists()))
    _REGISTROS = registros_
    _PROYECTOS = list(dict.fromkeys((x["dir"] / "projects").resolve() for x in lista if (x["dir"] / "projects").is_dir()))
    cola = memoria.get("cola")
    maquinas, avisos_config = maquinas_de(conf)
    if "idioma" in conf and IDIOMA is None:
        avisos_config.append(t("cfg.idioma", x=conf["idioma"]))
    cuenta_r = resumen.get("cuenta")
    if cuenta_r and resumen.get("activo", True):
        x = next((x for x in lista if x["nombre"] == cuenta_r), None)
        if not x:
            avisos_config.append(t("cfg.resumen_sin_cuenta", x=cuenta_r))
        elif not x["comando"]:
            avisos_config.append(t("cfg.resumen_sin_comando", x=cuenta_r))
    if tema not in (None, "oscuro") and tema not in TEMAS:
        avisos_config.append(t("cfg.tema_inexistente", x=tema))
    UMBRALES = {}
    tablas = ([(None, conf["umbrales"], "[umbrales]")] if "umbrales" in conf else []) \
        + [(n, tabla, f"[[cuenta]] {n}: umbrales") for n, tabla in umbrales_cuenta.items()]
    for cuenta_u, tabla, donde in tablas:
        UMBRALES[cuenta_u], avisos_u = umbrales_validos(tabla, donde, cuenta_u is None)
        avisos_config += avisos_u
    VENTANAS_CONFIG = {}
    if "ventanas" in conf:
        VENTANAS_CONFIG, avisos_v = ventanas_validas(conf["ventanas"])
        avisos_config += avisos_v
    return {"ts": time.time(), "cuentas": lista, "maquinas": maquinas, "error": error, "avisos": avisos_config,
            "resumen": {"cuenta": resumen.get("cuenta"), "activo": resumen.get("activo", True)},
            "delegador": bool(RUNS or registros_), "responder": deleg.get("responder") or RESPONDER,
            "acciones": bool(seccion("acciones").get("activas", True)) and not SOLO_LECTURA, "historial": historial_de(conf),
            "uso_activo": uso.get("activo", True), "uso_cada": uso.get("cada_s") or USO_CADA_S,
            "avisos_activo": avisos.get("activo", True), "sonido": avisos.get("sonido", True),
            "mem_activo": memoria.get("activo", True), "mem_cola": cola,
            "hay_cola": bool(cola) or any((x["dir"] / "hooks/mem-gate.sh").exists() for x in lista)}


