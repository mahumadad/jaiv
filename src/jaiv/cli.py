# jaiv:solo-fuente
# punto de entrada: panel(), hook(), doctor(), main()
import codecs, fcntl, json, os, re, select, shutil, sys, termios, time, tty
from jaiv import HOME, TTY, __version__, tomllib
from jaiv.textos import t
from jaiv.config import (
    abrir_estado, asegurar_estado, corta_home, ejecutable, escribir_estado, fijar_idioma, leer_config, oauth_de,
    ruta_config, setup,
)
from jaiv.identidad import filas_registro, registros
from jaiv.arbol import ALERTA, render
from jaiv.avisos import notificar, titulo_pestana, titulo_ventana
from jaiv.comun import CLAUDE_PROBADO, REFRESCO_S, TICK_S
from jaiv.tarjetas import VISTAS
from jaiv.uso import ESTADO
from jaiv.prs import GH, MEMINFO, PR_UNA_MAX_S
from jaiv.agentes import EVENTOS_MAX_B, HOOK_EVENTOS
from jaiv.maquinas import probar_maquina
from jaiv.hooks import declara_hook, settings_de
from jaiv.panel import Panel
from jaiv.historial import historial_cmd, resumen_doctor
from jaiv.acciones import MOUSE_OFF, MOUSE_ON, PORTAPAPELES, SI, detener_cmd, responder_cmd, snapshot
from jaiv.entrada import MOUSE_PARTIDO, entrada
# jaiv:fin
def panel(argv):
    """delegate panel [-m minutos] [--una [-g] [-z]]: tarjetas en vivo de todas las sesiones de Claude."""
    global SOLO_LECTURA
    SOLO_LECTURA = "--solo-lectura" in argv
    minutos = int(argv[argv.index("-m") + 1]) if "-m" in argv else 30
    p = Panel(minutos)
    p.uso.activo = p.uso.activo and "--sin-uso" not in argv
    p.uso.cargar()
    if "--json" in argv:  # solo lo de esta máquina: no pregunta a otras ni lanza /usage
        p.agentes.esperar(p.setup["cuentas"])
        p.recolectar()
        print(json.dumps(snapshot(p), ensure_ascii=False))
        return
    if "--una" in argv or not TTY or not sys.stdin.isatty():
        W, _ = shutil.get_terminal_size((180, 60))
        p.una = True
        p.agrupar, p.compacto = "-g" in argv, "-z" in argv
        if "-a" in argv:
            p.vista = VISTAS.index("cuentas")
        for bandera, vista in (("-M", "mapa"), ("-L", "carriles")):
            if bandera in argv:
                p.vista = VISTAS.index(vista)
        if p.uso.activo:
            p.uso.esperar()
        p.memoria.esperar()
        p.agentes.esperar(p.setup["cuentas"])
        p.maquinas.esperar()
        p.recolectar()
        p.prs.esperar(p.urls_pr(), PR_UNA_MAX_S)
        print("\n".join(p.pantalla(W, 10_000, interactivo=False)))
        p.uso.cerrar()
        p.prs.cerrar()
        p.maquinas.cerrar()
        return
    p.ingiere = True  # solo el panel interactivo guarda en el historial
    fd = sys.stdin.fileno()
    viejo = termios.tcgetattr(fd)
    tty.setcbreak(fd)
    sys.stdout.write(f"\033]2;{titulo_ventana()}\007\033[?25l" + MOUSE_ON)  # con ese título el click encuentra la ventana
    ultimo, titulo_puesto = 0.0, titulo_ventana()
    utf8 = codecs.getincrementaldecoder("utf-8")("ignore")  # una ñ pegada puede quedar partida entre dos lecturas
    try:
        while True:
            p.uso.tick()
            p.memoria.tick()
            p.agentes.tick(p.setup["cuentas"])
            p.maquinas.tick()
            p.prs.tick(p.urls_pr())
            p.revisar_replies()
            p.revisar_mouse(time.time())
            if time.time() - ultimo >= REFRESCO_S:
                p.recolectar()
                ultimo = time.time()
                p.avisar()
            p.resumenes.tick(p.items)
            p.atender_salto()
            W, H = shutil.get_terminal_size()
            lineas = p.pantalla(W, H)
            if p.hay_cambio(lineas):  # lo quieto no se repinta
                sys.stdout.write("\033[H" + "\n".join(l + "\033[K" for l in lineas) + "\033[J")
            titulo = titulo_pestana(len(p.bandeja()))
            if titulo != titulo_puesto:  # OSC 0: título de ventana y de pestaña
                sys.stdout.write(f"\033]0;{titulo}\007")
                titulo_puesto = titulo
            sys.stdout.flush()
            listo, _, _ = select.select([fd], [], [], TICK_S)
            if not listo:
                continue
            crudo = os.read(fd, 64)
            # una ráfaga de mouse puede partirse a mitad de secuencia: juntarla, o su cola «m» abre el mapa
            while MOUSE_PARTIDO.search(crudo) and select.select([fd], [], [], 0.05)[0]:
                crudo += os.read(fd, 64)
            # el click clásico X10 manda coordenadas >95 como bytes >127, que no son UTF-8: leerlos byte a byte
            k = crudo.decode("latin-1") if crudo.startswith(b"\x1b[M") else utf8.decode(crudo)
            if os.environ.get("JAIV_DEBUG"):
                with open(HOME / ".local/state/jaiv-teclas.log", "a") as dbg:
                    dbg.write(f"{time.strftime('%H:%M:%S')} {k!r}\n")
            if not entrada(p, k, fd):
                break
    except KeyboardInterrupt:
        pass
    finally:
        p.uso.cerrar()
        p.prs.cerrar()
        p.maquinas.cerrar()
        p.resumenes.cerrar()
        if p.historial:
            p.historial.cerrar()
        termios.tcsetattr(fd, termios.TCSADRAIN, viejo)
        sys.stdout.write(MOUSE_OFF + "\033]0;\007\033]2;\007\033[?25h\033[2J\033[H")


def hook():
    """jaiv hook: anota en eventos.jsonl un evento Notification o Stop que Claude Code entrega por stdin. Rápido, sin
    dependencias y sin fallar nunca: un hook que sale con error le estorba a la sesión."""
    try:
        d = json.loads(sys.stdin.read())
        sid, evento, tipo = d["session_id"], d["hook_event_name"], d.get("notification_type")
        if isinstance(sid, str) and evento in HOOK_EVENTOS:
            asegurar_estado()
            linea = json.dumps({"ts": time.time(), "sid": sid, "evento": evento, "tipo": tipo if isinstance(tipo, str) else None})
            eventos = ESTADO / "eventos.jsonl"
            try:  # perder la rotación no importa, perder el evento sí
                if eventos.stat().st_size > EVENTOS_MAX_B:
                    with abrir_estado(ESTADO / "eventos.lock", "a") as candado:
                        fcntl.flock(candado, fcntl.LOCK_EX)  # con el candado se vuelve a mirar: otro hook pudo rotar ya y no hay que rotar lo nuevo
                        if eventos.stat().st_size > EVENTOS_MAX_B:
                            os.replace(eventos, ESTADO / "eventos.jsonl.1")
            except OSError:
                pass
            with abrir_estado(eventos, "a") as f:
                f.write(linea + "\n")
    except Exception:
        pass


def texto_config(conf):
    """La config con lo detectado. El correo va comentado: no se muestra si no lo activas."""
    cadena = lambda v: json.dumps(v, ensure_ascii=False)
    datos = {"cuenta": [{"nombre": x["nombre"], "config_dir": corta_home(x["dir"]), "color": x["color_nombre"]}
                        | ({"comando": x["comando"]} if x["comando"] else {}) for x in conf["cuentas"]]}
    if len(registros()) == 1:
        datos["delegador"] = {"registro": corta_home(registros()[0])}
    if not tomllib:
        return json.dumps(datos, ensure_ascii=False, indent=2) + "\n"
    bloques = []
    for x, d in zip(datos["cuenta"], conf["cuentas"]):
        correo = oauth_de(d["dir"]).get("emailAddress")
        bloques.append("[[cuenta]]\n" + "".join(f"{k} = {cadena(v)}\n" for k, v in x.items())
                       + (f"# alias = {cadena(correo)}\n" if correo else ""))
    if "delegador" in datos:
        bloques.append(f"[delegador]\nregistro = {cadena(datos['delegador']['registro'])}\n")
    return "\n".join(bloques)


def doctor(primer=False):
    """Qué detecta jAIv en esta máquina; con terminal y sin config, ofrece guardarla."""
    conf, destino = setup(), ruta_config()
    fila = lambda nombre, valor: print(f"  {nombre:22} {valor}")
    herramienta = lambda *n: next((x for x in n if shutil.which(x)), None)
    print(t("doc.titulo_primer" if primer else "doc.titulo"))
    fila(f"Python {sys.version_info[0]}.{sys.version_info[1]}", "✓")
    claude = ejecutable("claude")
    fila(t("doc.claude"), f"✓ {claude}" if claude else t("doc.no_esta"))
    fila(t("doc.config"), conf["error"] or (f"✓ {destino}" if destino.exists() else t("doc.config_no_hay")))
    for aviso in conf["avisos"]:
        fila("⚠ " + t("doc.config"), aviso)
    fila(t("doc.cuentas"), len(conf["cuentas"]))
    for x in conf["cuentas"]:
        d, o = x["dir"], oauth_de(x["dir"])
        p = d / "projects"
        if not p.is_dir():
            proy = t("doc.sin_projects")
        elif p.is_symlink():
            proy = t("doc.projects_compartido", ruta=corta_home(p.resolve()) if p.resolve().is_relative_to(HOME) else p.resolve())
        else:
            proy = t("doc.projects_propio", n=len(list(p.glob("*/*.jsonl"))))
        print(f"    {corta_home(d):20} {t('doc.sesion_ok') if o else t('doc.sesion_no')} · {proy}")
        uso = " ".join(x["comando"]) if x["comando"] and ejecutable(x["comando"][0]) else None
        falta = x["falta"] or (x["comando"][0] if x["comando"] else None)
        print(t("doc.nombre", x=x["nombre"]) + (t("doc.uso_con", x=uso) if uso else
              t("doc.sin_uso_falta", x=falta) if falta else t("doc.sin_uso_comando")))
        if o.get("emailAddress") and x["nombre"] != o["emailAddress"]:
            print(t("doc.alias", x=o["emailAddress"]))
        guard = next((f for f in settings_de(d) if declara_hook(f, "PreToolUse")), None)
        print(t("doc.guard") + (f"✓ {corta_home(guard)}" if guard else t("doc.guard_no")))
    fila(t("doc.acciones"), t("doc.acciones_si") if conf["acciones"] else t("doc.acciones_config") if conf["error"] else t("doc.acciones_no"))
    tsv = [r / "padres.tsv" for r in registros() if (r / "padres.tsv").exists()]
    workers = len({f[2] for f in filas_registro()})
    fila(t("doc.delegador"), t("doc.delegador_ok", x=", ".join(map(str, tsv)), n=workers) if tsv else t("doc.delegador_no"))
    if conf["maquinas"]:
        fila(t("doc.maquinas"), len(conf["maquinas"]))
        for x in conf["maquinas"]:
            n, motivo = probar_maquina(x)
            print(f"    {x['nombre']:20} {x['ssh']} · " + (t("doc.maquina_sesion", n=n) if n == 1 else t("doc.maquina_sesiones", n=n) if n is not None else f"✗ {motivo}"))
    p = Panel(30)
    r = conf["resumen"]
    problema = next((a for a in conf["avisos"] if a.startswith("[resumen]")), None)
    fila(t("doc.resumen"), t("doc.resumen_apagado") if not r["cuenta"] or not r["activo"] else f"✗ {problema}" if problema
         else t("doc.resumen_ok", x=r["cuenta"]))
    fila(t("doc.historial"), resumen_doctor(conf["historial"]))
    items = p.recolectar()
    sin_guard = [f"{it['sid'][:8]} ({it['cuenta']})" for it in items if "bypass sin guard" in it["alarmas"]]
    if sin_guard:
        fila(t("doc.sin_guard"), ", ".join(sin_guard))
    versiones = {v for it in items if re.fullmatch(r"\d+(\.\d+)*", v := it["s"].version)}
    visto = max(versiones, key=lambda v: tuple(map(int, v.split(".")))) if versiones else "—"
    fila("Claude Code", t("doc.claude_visto", x=visto, y=CLAUDE_PROBADO))
    activo = next((f for x in conf["cuentas"] for f in settings_de(x["dir"]) if declara_hook(f, "Notification", "jaiv hook")), None)
    fila(t("doc.hook"), f"✓ {corta_home(activo)}" if activo else t("doc.hook_no"))
    if not activo:
        gancho = [{"hooks": [{"type": "command", "command": "jaiv hook"}]}]
        print(t("doc.hook_como"))
        print("".join("      " + ln + "\n" for ln in json.dumps({"hooks": {"Notification": gancho, "Stop": gancho}}, indent=2).splitlines()), end="")
    aviso = herramienta("terminal-notifier", "osascript", "notify-send")
    fila(t("doc.avisos"), f"✓ {aviso}" if aviso else t("doc.avisos_solo"))
    mem = "macOS" if shutil.which("vm_stat") else "Linux" if MEMINFO.exists() else None
    fila(t("doc.memoria"), f"✓ {mem}" + (t("doc.memoria_cola") if conf["hay_cola"] else "") if mem else t("doc.memoria_no"))
    fila(t("doc.gh"), f"✓ {ejecutable(GH)}" if ejecutable(GH) else t("doc.gh_no"))
    porta = herramienta(*(cmd[0] for cmd in PORTAPAPELES))
    fila(t("doc.portapapeles"), f"✓ {porta}" if porta else t("doc.portapapeles_no"))
    if destino.exists() or not sys.stdin.isatty():
        return
    if input(t("doc.guardar", x=destino)).strip().lower() in ("s", "y", *SI):
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(texto_config(conf))
        print(t("doc.guardado", x=destino))


def primer_arranque():
    """Una sola vez, sin config y en una terminal."""
    marca = ESTADO / "primer-arranque"
    if not (TTY and sys.stdin.isatty()) or ruta_config().exists() or marca.exists():
        return
    try:
        asegurar_estado()
        escribir_estado(marca, "")
        doctor(primer=True)
        input(t("doc.enter"))
    except (OSError, EOFError):
        pass


def main(argv):
    fijar_idioma(leer_config()[0])  # antes que la ayuda y los usos: también hablan en el idioma de la config
    if argv[:1] in (["responder"], ["detener"]):  # antes que la ayuda: el texto de una respuesta puede ser «-h»
        if argv[0] == "responder" and len(argv) >= 3:
            return responder_cmd(argv[1], " ".join(argv[2:]))
        if argv[0] == "detener" and len(argv) == 2:
            return detener_cmd(argv[1])
        print(t("uso." + argv[0]), file=sys.stderr)
        return 2
    if any(a in ("-h", "--help") for a in argv):
        print(t("ayuda"))
        return
    if "--version" in argv:
        print(f"jaiv {__version__}")
        return
    if argv[:1] == ["hook"]:
        hook()
        return
    if argv[:1] == ["historial"]:
        return historial_cmd(argv[1:])
    if argv[:1] == ["doctor"]:
        try:
            doctor()
        except (KeyboardInterrupt, EOFError):  # Ctrl-C o Ctrl-D ante «¿Guardar?»: no se guarda nada
            print()
        return
    if argv[:1] != ["arbol"]:  # jaiv = panel; "panel" se acepta por compatibilidad con delegate panel
        if "--una" not in argv and "--json" not in argv:
            try:
                primer_arranque()
            except KeyboardInterrupt:  # quien corta el primer arranque no quiere el panel
                print()
                return
        panel([x for x in argv if x != "panel"])
        return
    argv = argv[1:]
    vivo = "-w" in argv
    nums = [a for a in argv if a.isdigit()]
    horas = int(nums[0]) if nums else 24
    if not vivo:
        print(render(horas)[0])
        return
    avisados = None  # en la primera vuelta solo registra lo que ya había, sin avisar
    try:
        while True:
            txt, eventos = render(horas)
            if avisados is None:
                avisados = {k for k, _ in eventos}
            for k, msg in eventos:
                if k not in avisados:
                    avisados.add(k)
                    notificar(msg, k.rsplit(":", 1)[1] in ALERTA)  # colgado y loop, sin sonido
            sys.stdout.write("\033[H\033[2J" + time.strftime("%H:%M:%S") +
                             t("arbol.ultimas", horas=horas) + txt + "\n")
            sys.stdout.flush()
            time.sleep(3)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
