# jaiv:solo-fuente
# responder y detener workers; snapshot() de esta máquina
import os, re, shlex, signal, subprocess, time
from jaiv import COSTO_MOSTRAR, HOME, SNAPSHOT_VERSION
from jaiv.textos import t
from jaiv.config import asegurar_estado, escribir_estado, setup
from jaiv.identidad import filas_registro, ruta_run
from jaiv.transcripts import corto, en_curso
from jaiv.procesos import corriendo, es_de_sesion
from jaiv.tarjetas import titulo_de
from jaiv.uso import ESTADO
# jaiv:fin
def args_reply(responder, sid, carpeta, msg):
    """El comando de [delegador] responder con {sid}, {dir} y {mensaje} puestos."""
    if msg.startswith("-"):
        msg = " " + msg  # claude -p lo leería como una opción
    partes = {"sid": sid, "dir": carpeta, "mensaje": msg}
    return [re.sub(r"\{(sid|dir|mensaje)\}", lambda g: partes[g[1]], a) for a in responder]


def lanzar_respuesta(args, sid, padre, **kw):
    """Lanza el reply desprendido, con su salida en runs/reply-<id>.log → (proceso, log). OSError si no arranca."""
    log = ruta_run(f"reply-{sid}.log")
    # delegate anota como padre a CLAUDE_CODE_SESSION_ID: el orquestador del worker, no "sin-padre"
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
    if padre and padre != "sin-padre":
        env["CLAUDE_CODE_SESSION_ID"] = padre
    with log.open("a") as salida:
        return subprocess.Popen(args, stdout=salida, stderr=subprocess.STDOUT, start_new_session=True, env=env, **kw), log


def worker_de(sid):
    """(padre, carpeta) del worker que el registro anota con ese id (su última fila que no es un reply), o None."""
    fila = None
    for _, padre, hijo, rol, carpeta, _ in filas_registro():
        if hijo == sid and rol != "reply":
            fila = (padre, carpeta)
    return fila


def responder_cmd(sid, msg):
    """jaiv responder <id> <texto>: lo que hace la tecla r, sin preguntar (lo corre otro jAIv por ssh). Solo sobre workers
    del registro y parados; lanza el reply desprendido y vuelve. 0 si lo lanzó."""
    conf = setup()
    if not conf["acciones"]:
        print(t("c.solo_lectura"))
        return 1
    worker = worker_de(sid)
    if not worker:
        print(t("c.no_worker", sid=sid[:8]))
        return 1
    pidfile = ESTADO / f"reply-{sid}.pid"  # el delegate puede tardar en arrancar claude: pids_worker aún no lo ve
    try:
        os.kill(int(pidfile.read_text()), 0)
        en_vuelo = True
    except PermissionError:
        en_vuelo = True
    except (OSError, ValueError):
        en_vuelo = False
    if en_vuelo or pids_worker(sid):  # dos claude sobre la misma sesión se pisan el transcript
        print(t("c.trabajando", sid=sid[:8]))
        return 1
    padre, carpeta = worker
    args = args_reply(conf["responder"], sid, carpeta or str(HOME), msg)
    try:
        proc, log = lanzar_respuesta(args, sid, padre, stdin=subprocess.DEVNULL)
    except OSError as error:
        print(t("a.no_lanzar", x=args[0], error=error))
        return 1
    try:
        asegurar_estado()
        escribir_estado(pidfile, str(proc.pid))
    except OSError:
        pass  # sin dónde anotarlo, solo queda la guarda por procesos claude
    print(t("c.lanzada", sid=sid[:8], log=log))
    return 0


def detener_cmd(sid):
    """jaiv detener <id>: lo que hace la tecla x, sin preguntar (lo corre otro jAIv por ssh). SIGTERM a su único proceso."""
    if not setup()["acciones"]:
        print(t("c.solo_lectura"))
        return 1
    if not worker_de(sid):
        print(t("c.no_worker", sid=sid[:8]))
        return 1
    pids = pids_worker(sid)
    if not pids:
        print(t("c.no_corre", sid=sid[:8]))
        return 1
    if len(pids) > 1:
        print(t("a.hay_pids", n=len(pids), sid=sid[:8], pids=", ".join(map(str, pids))))
        return 1
    try:
        os.kill(pids[0], signal.SIGTERM)
    except OSError as error:
        print(t("a.no_pude_detener", pid=pids[0], error=error.strerror or error))
        return 1
    print(t("a.detenido", sid=sid[:8], pid=pids[0]))
    return 0


def snapshot(p):
    """El estado de esta máquina para `jaiv --json` (esquema en el README): solo las sesiones de aquí."""
    procesos = en_curso()
    uso = {n: {"ts": d["ts"], "limites": [{"nombre": n_, "pct": pct, "reinicia": reset} for n_, pct, reset in d["limites"]],
               "extra": d.get("extra", "")} for n, d in p.uso.datos.items() if d["limites"]}
    sesiones = [{"id": it["sid"], "nombre": titulo_de(it), "cwd": it["s"].cwd, "rama": it["s"].rama, "cuenta": it["cuenta"],
                 "tipo": it["tipo"], "estado": it["est"], "grupo": it["grupo"], "alarmas": it["alarmas"], "padre": it["padre"], "padre_origen": it["padre_origen"],
                 "familia": it["raiz"] if it["fam"] else None, "worker": it["worker"],
                 "corriendo": bool(it["worker"] and corriendo(it["sid"], procesos)), "pregunta": p.por_responder(it),
                 "final": it["final"], "accion": it["s"].accion, "actividad": it["s"].mtime, "inicio": it["s"].inicio or None,
                 "proveedor": it["proveedor"], "modelo": it["s"].modelo, "ctx": it["s"].ctx, "costo": it["s"].costo if COSTO_MOSTRAR else None, "prs": it["s"].prs, "modo": it["s"].modo}
                for it in p.items if "maquina" not in it]
    return {"version": SNAPSHOT_VERSION, "ts": time.time(),
            "cuentas": [{"nombre": x["nombre"], "uso": uso.get(x["nombre"])} for x in p.setup["cuentas"]], "sesiones": sesiones}


def inicio_de(pid):
    """La hora de inicio de un proceso según ps (lstart, en el locale C: no cambia con el idioma); "" si no la da."""
    try:
        return subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True,
                              env={**os.environ, "LC_ALL": "C"}).stdout.strip()
    except OSError:
        return ""


def pids_worker(sid):
    """Pids de los claude que corren esa sesión (lo normal: ninguno o uno)."""
    try:
        ps = subprocess.run(["ps", "-axo", "pid=,args="], capture_output=True, text=True).stdout
    except OSError:
        return []
    filas = (ln.strip().partition(" ") for ln in ps.splitlines())
    return [int(pid) for pid, _, args in filas if es_de_sesion(args.strip(), sid)]


MOUSE_ON, MOUSE_OFF = "\033[?1000h\033[?1002h\033[?1006h", "\033[?1006l\033[?1002l\033[?1000l"


SI = ("si", "sí", "yes")  # confirmar una acción pide la palabra entera, nunca una letra


PORTAPAPELES = (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"])


def copiar(texto_):
    for cmd in PORTAPAPELES:
        try:
            subprocess.run(cmd, input=texto_, text=True, check=True)
            return True
        except (OSError, subprocess.CalledProcessError):
            pass
    return False


ABRIR = (["open"], ["xdg-open"])
DOBLE_S = 2  # la segunda pulsación de x (vista rápida) tiene que llegar en este plazo


def abrir(url):
    for cmd in ABRIR:
        try:
            subprocess.run([*cmd, url], check=True, timeout=5, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except (OSError, subprocess.SubprocessError):
            pass
    return False


def comando_resume(p, it):
    """El comando para retomar la sesión en una terminal: en su carpeta y con la cuenta que la corre."""
    x = next((x for x in p.setup["cuentas"] if x["nombre"] == it["cuenta"].rstrip("?")), None)
    base = shlex.join(x["comando"]) if x and x["comando"] else f"CLAUDE_CONFIG_DIR={shlex.quote(str(x['dir']))} claude" if x else "claude"
    cwd = it["s"].cwd_inicial or it["s"].cwd
    return (f"cd {shlex.quote(cwd)} && " if cwd else "") + f"{base} --resume {it['sid']}"


def worker_ocupado(p, it):
    """Dos claude sobre la misma sesión se pisan el transcript: ya contestaste, o su proceso sigue vivo."""
    return it["sid"] in p.replies or (it["corriendo"] if "maquina" in it else bool(pids_worker(it["sid"])))


def abrir_rapida(p):
    it = p.elegida()
    if not it:
        p.aviso = t("a.elige")
        return
    p.sel_sid, p.rapida = it["sid"], True  # r, x, y y los números actúan sobre la que ves en el panel


def solo_lectura(p):
    """¿Están apagadas las acciones? Lo dice en el aviso: r, x, b y las opciones numeradas no lanzan nada."""
    if p.setup["acciones"]:
        return False
    p.aviso = t("a.solo_lectura")
    return True


def responder_opcion(p, n):
    """Con la vista rápida abierta, la tecla n envía la opción n de la pregunta a su worker."""
    if solo_lectura(p):
        return
    it = p.fijada()
    if not it:
        p.aviso = t("a.elige")
        return
    opciones = p.pregunta_y_opciones(it)[1]
    if not 1 <= n <= len(opciones):
        p.aviso = t("a.sin_opcion", n=n)
    elif not it["worker"]:
        p.aviso = t("a.opciones_ventana")
    elif worker_ocupado(p, it):
        p.aviso = t("a.ocupado", x=corto(titulo_de(it), 60))
    else:
        p.lanzar_reply(it, opciones[n - 1])


def detener_ya(p, it):
    """Detiene al worker sin volver a preguntar: la confirmación fue la segunda pulsación."""
    sid = it["sid"]
    if "maquina" in it:
        p.lanzar_ssh(it, ["jaiv", "detener", sid], p.detenciones, "detener")
        return
    pids = pids_worker(sid)
    if len(pids) != 1:
        p.aviso = t("a.hay_procesos", n=len(pids), sid=sid[:8]) if pids else t("a.ya_no_corre", sid=sid[:8])
        return
    try:
        os.kill(pids[0], signal.SIGTERM)
    except OSError as error:
        p.aviso = t("a.no_pude_detener", pid=pids[0], error=error.strerror or error)
    else:
        p.aviso = t("a.detenido", sid=sid[:8], pid=pids[0])


def detener_doble(p):
    """x en la vista rápida: la primera pulsación arma, la segunda dentro de DOBLE_S segundos detiene."""
    if solo_lectura(p):
        return
    it = p.fijada()
    if not it:
        p.aviso = t("a.elige")
        return
    if not it["worker"] or not (it["corriendo"] if "maquina" in it else pids_worker(it["sid"])):
        p.aviso = t("a.solo_detener")
        p.armado = None
        return
    ahora = time.time()
    if p.armado and p.armado[0] == it["sid"] and 0 <= ahora - p.armado[1] <= DOBLE_S:
        p.armado = None
        detener_ya(p, it)
    else:
        p.armado = (it["sid"], ahora)
        p.aviso = t("a.pulsa_x", s=DOBLE_S, x=corto(titulo_de(it), 60))


