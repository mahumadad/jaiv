# jaiv:solo-fuente
# Agentes (`claude agents --json`) y las constantes de los eventos de hook
import json, os, subprocess, threading, time
from jaiv import HOME
from jaiv.config import ejecutable
# jaiv:fin
AGENTES_CADA_S = 10  # `claude agents --json` se consulta a lo más cada tanto
AGENTES_MAX_S = 3    # y un comando que tarda más se corta
AGENTES_VIGENCIA_S = 6 * AGENTES_CADA_S  # una lectura más vieja que esto ya no dice nada de la sesión
# ESTADO/eventos.jsonl lo escribe `jaiv hook`: una línea {ts, sid, evento, tipo} por aviso
EVENTOS_LEE_B = 65536  # el panel solo lee el final del archivo
EVENTOS_MAX_B = 1_000_000  # eventos.jsonl pasa a eventos.jsonl.1 al llegar a este tamaño
EVENTO_MAX_S = 3600    # un aviso más viejo que esto ya no marca nada
HOOK_EVENTOS = ("Notification", "Stop")
# notification_type de Claude Code (2.1.337) que piden algo tuyo; idle_prompt y agent_completed no
NECESITAN = ("permission_prompt", "worker_permission_prompt", "agent_needs_input", "elicitation_dialog", "elicitation_url_dialog")


class Agentes:
    """`claude agents --json` por cuenta, leído en un hilo. Si el comando no existe, falla o tarda, no hay datos y
    el panel sigue con lo que deduce de los transcripts."""

    def __init__(self):
        self.datos, self.ultimo, self.hilo = {}, 0.0, None  # sessionId → (cuándo se leyó, fila)
        self._por_cuenta = {}

    def tick(self, cuentas):
        if time.time() - self.ultimo >= AGENTES_CADA_S and not (self.hilo and self.hilo.is_alive()):
            self.ultimo = time.time()
            self.hilo = threading.Thread(target=self._leer, args=(cuentas,), daemon=True)
            self.hilo.start()

    def esperar(self, cuentas, max_s=5):
        self.tick(cuentas)
        if self.hilo:
            self.hilo.join(max_s)

    def _leer(self, cuentas):
        claude = ejecutable("claude")
        if not claude:
            return
        for x in cuentas:
            env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
            if x["dir"] != HOME / ".claude":
                env["CLAUDE_CONFIG_DIR"] = str(x["dir"])
            try:
                r = subprocess.run([claude, "agents", "--json"], capture_output=True, text=True, errors="replace",
                                   timeout=AGENTES_MAX_S, env=env)
                filas = json.loads(r.stdout) if r.returncode == 0 else None
            except (OSError, subprocess.TimeoutExpired, ValueError):
                continue  # se queda la última lectura buena de esa cuenta
            if isinstance(filas, list):
                ahora = time.time()
                self._por_cuenta[x["nombre"]] = {f["sessionId"]: (ahora, f) for f in filas
                                                 if isinstance(f, dict) and isinstance(f.get("sessionId"), str)}
        self.datos = {sid: v for d in self._por_cuenta.values() for sid, v in d.items()}


