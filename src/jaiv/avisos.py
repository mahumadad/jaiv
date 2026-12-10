# jaiv:solo-fuente
# título de ventana, saltar a una sesión y notificaciones
import os, re, shlex, shutil, subprocess, sys, threading
from jaiv import HOME, TTY
from jaiv.textos import t
from jaiv.transcripts import limpio
# jaiv:fin
SALTAR = HOME / ".local/state/jaiv-saltar"  # el click en una notificación deja aquí (+ -pid) el id a abrir
SALTAR_MAX_S = 30  # un pedido más viejo es de un click que nadie atendió
APPS_TERMINAL = {"iTerm.app": "iTerm", "ghostty": "Ghostty", "WezTerm": "WezTerm", "vscode": "Visual Studio Code"}


def titulo_ventana():
    return f"jAIv-{os.getpid()}"  # único: otra ventana en ~/.local/share/jaiv no se confunde (ASCII: va en un comando)


def titulo_pestana(n):
    """«3 te esperan · jAIv-<pid>»: los asuntos de «Te necesitan». Sin ninguno queda el título único de siempre,
    del que depende el click en una notificación."""
    return (t("pestana.espera" if n == 1 else "pestana.esperan", n=n) if n else "") + titulo_ventana()


def ruta_saltar():
    return SALTAR.with_name(f"{SALTAR.name}-{os.getpid()}")  # con dos jAIv abiertos, cada uno atiende el suyo


def comando_saltar(sid):
    """Lo que corre al hacer click: pide el salto y trae al frente la terminal de jAIv."""
    pedir = f"mkdir -p {shlex.quote(str(SALTAR.parent))} && printf %s {sid} > {shlex.quote(str(ruta_saltar()))}"
    app = os.environ.get("TERM_PROGRAM") or "Apple_Terminal"
    if app == "Apple_Terminal":
        return (pedir + " && /usr/bin/osascript -e 'tell application \"Terminal\"' -e 'activate' "
                f"-e 'set index of (first window whose name contains \"{titulo_ventana()}\") to 1' -e 'end tell'")
    return pedir + (f" && /usr/bin/open -a {shlex.quote(APPS_TERMINAL[app])}" if app in APPS_TERMINAL else "")


def en_ssh():
    return bool(os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"))


def notificar(mensaje, sonido=False, sid=None):
    if en_ssh():  # sin escritorio aquí: avisa tu terminal, al otro lado: OSC 9 y, si el aviso suena, la campana
        sys.stdout.write(("\a" if sonido else "") + "\033]9;" + limpio(mensaje) + "\a")
        sys.stdout.flush()
        return
    avisador = shutil.which("terminal-notifier") if sid else None
    if avisador:
        # terminal-notifier pide escapar un "[" inicial
        args = [avisador, "-title", "jAIv", "-message", "\\" + mensaje if mensaje.startswith("[") else mensaje,
                "-group", f"jaiv-{sid}"] + (["-sound", "Glass"] if sonido else [])  # por agente: no se pisan
        if re.fullmatch(r"[0-9a-f-]+", sid):  # va dentro de un comando de shell: nada más que un id
            args += ["-execute", comando_saltar(sid)]
        # terminal-notifier con -execute queda esperando el click: lanzarlo sin esperar, o congela el panel
        p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)

        def respaldo():
            try:
                if p.wait(timeout=3) != 0:  # sin permiso de notificaciones (sale con 3): el aviso de siempre
                    avisar_osascript(mensaje, sonido)
            except subprocess.TimeoutExpired:
                pass  # el aviso se mostró y espera el click
        hilo = threading.Thread(target=respaldo, daemon=True)
        hilo.start()
        return hilo
    avisar_osascript(mensaje, sonido)


def avisar_osascript(mensaje, sonido=False):
    # El texto va como argumento, no interpolado en el script de AppleScript.
    try:
        subprocess.run(["osascript", "-e", "on run argv", "-e",
                        'display notification (item 1 of argv) with title "jAIv"' + (' sound name "Glass"' if sonido else ""),
                        "-e", "end run", mensaje], capture_output=True)
        return
    except OSError:
        pass  # sin osascript (fuera de macOS)
    try:
        subprocess.run(["notify-send", "--", "jAIv", mensaje], capture_output=True)
    except OSError:
        if TTY:  # queda en el historial (tecla n) y suena la campana
            sys.stdout.write("\a")
            sys.stdout.flush()


