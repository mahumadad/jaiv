#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Synthetic data for jAIv: a throwaway HOME with two accounts and made-up sessions.

  python3 tools/demo.py                  build it, open the panel on it, delete it on exit
  python3 tools/demo.py --screenshots    regenerate docs/screenshots/*.svg, with the animated demo*.svg: English (*-en) and Spanish
                                         (and *.png if Chrome is installed)

Nothing is read from your own sessions: HOME points to a temporary folder, and ps, claude and the
memory commands are replaced by stubs, so no real process shows up.
"""
import fcntl, json, os, pty, re, select, shutil, struct, subprocess, sys, tempfile, termios, time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
from ansi2svg import to_animated_svg, to_svg  # noqa: E402

W, H = 160, 45
NOW = time.time()

PERSONAL_UUID = "00000000-0000-4000-8000-00000000000a"
WORK_UUID = "00000000-0000-4000-8000-00000000000b"
ORCH = "a1f4c2d8-1111-4000-8000-000000000001"
IMPL = "b7e09a31-2222-4000-8000-000000000002"
CHECK = "c3d85f76-3333-4000-8000-000000000003"
LOOP = "d90b1e4c-4444-4000-8000-000000000004"
EXPLORE = "e52a7b09-5555-4000-8000-000000000005"
API_ERR = "f18c6d23-6666-4000-8000-000000000006"
DOCS = "9b2e4f61-7777-4000-8000-000000000007"
SUB = "a0b1c2d3e4f5a6b7"

OPUS, SONNET, HAIKU = "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"


def iso(ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - ago))


class Session:
    """Builds the JSONL entries of one session; every method takes "seconds ago"."""

    def __init__(self, sid, cwd, branch, model, account, title, entry="cli", mode="bypassPermissions"):
        self.sid, self.model, self.last, self.n = sid, model, 10 ** 9, 0
        self.base = {"cwd": cwd, "gitBranch": branch, "entrypoint": entry, "sessionId": sid}
        self.rows = [{"type": "session-owner", "sessionId": sid, "accountUuid": account},
                     {"type": "permission-mode", "sessionId": sid, "permissionMode": mode},
                     {"type": "ai-title", "sessionId": sid, "aiTitle": title}]

    def _add(self, kind, ago, **extra):
        self.last = min(self.last, ago)
        self.rows.append({"type": kind, "timestamp": iso(ago), **self.base, **extra})

    def _say(self, ago, content, stop, ctx):
        self.n += 1
        usage = {"input_tokens": 12, "cache_read_input_tokens": ctx, "output_tokens": 900}
        self._add("assistant", ago, message={"id": f"msg_{self.sid[:8]}_{self.n}", "model": self.model,
                                             "role": "assistant", "stop_reason": stop, "content": content,
                                             "usage": usage})

    def user(self, ago, text):
        self._add("user", ago, message={"role": "user", "content": text})

    def text(self, ago, text, ctx, stop="end_turn"):
        self._say(ago, [{"type": "text", "text": text}], stop, ctx)

    def tool(self, ago, name, inp, ctx, took=None, error=False, output="ok"):
        """A tool call; with took=None it is still running."""
        self.n += 1
        tid = f"toolu_{self.sid[:8]}_{self.n}"
        self._say(ago, [{"type": "tool_use", "id": tid, "name": name, "input": inp}], "tool_use", ctx)
        if took is not None:
            self._add("user", ago - took, message={"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": tid, "is_error": error, "content": output}]})

    def bash(self, ago, command, description, ctx, **kw):
        self.tool(ago, "Bash", {"command": command, "description": description, **kw.pop("inp", {})}, ctx, **kw)

    def pr(self, ago, number, repo):
        self.rows.append({"type": "pr-link", "timestamp": iso(ago), "sessionId": self.sid, "prNumber": number,
                          "prRepository": repo, "prUrl": f"https://github.com/{repo}/pull/{number}"})
        self.last = min(self.last, ago)

    def cost(self, usd, added, removed, started):
        self.rows.append({"type": "cost-state", "sessionId": self.sid, "totalCostUSD": usd,
                          "totalLinesAdded": added, "totalLinesRemoved": removed,
                          "startTime": int((NOW - started) * 1000)})

    def write(self, folder, name=None):
        folder.mkdir(parents=True, exist_ok=True)
        f = folder / f"{name or self.sid}.jsonl"
        f.write_text("".join(json.dumps(r) + "\n" for r in self.rows))
        os.utime(f, (NOW - self.last, NOW - self.last))


def sessions(shop):
    """The story: an orchestrator that ships a checkout feature with four workers, plus two loose sessions."""
    o = Session(ORCH, shop, "feat/checkout-v2", OPUS, PERSONAL_UUID, "Ship checkout v2")
    o.user(1560, "Ship checkout v2: split the work, delegate to workers and keep an eye on CI.")
    o.text(1540, "I will map the callers first, then run implementation and review in parallel.", 52_000, "tool_use")
    o.bash(1500, 'delegate explorar "Map every caller of PriceService"', "Delegate the caller map", 61_000, took=240)
    o.tool(1200, "Write", {"file_path": f"{shop}/docs/checkout-plan.md", "content": "…"}, 118_000, took=2)
    for ago, role, what in ((1100, "implementar", "payment retry queue"), (900, "checker", "checkout API review"),
                            (800, "implementar", "flaky inventory test")):
        o.bash(ago, f'delegate {role} "{what}"', f"Delegate: {what}", 190_000 + (1100 - ago) * 400,
               took=1, output=f"Command running in background with ID: b{ago}.", inp={"run_in_background": True})
    o.text(120, "Three workers are running. Checking the webhook handlers while they finish.", 405_000, "tool_use")
    o.tool(40, "Agent", {"description": "Find webhook handlers", "subagent_type": "Explore"}, 412_000)
    o.cost(7.42, 86, 4, 1600)

    sub = Session(ORCH, shop, "feat/checkout-v2", HAIKU, PERSONAL_UUID, "")
    sub.rows = []
    sub.user(40, "Find every webhook handler that touches order state.")
    sub.tool(35, "Grep", {"pattern": "onWebhook\\("}, 14_000, took=1)
    sub.tool(24, "Read", {"file_path": f"{shop}/src/webhooks/payments.ts"}, 22_000, took=1)
    sub.tool(6, "Grep", {"pattern": "order\\.status"}, 31_000)

    i = Session(IMPL, shop, "feat/payment-retry", SONNET, WORK_UUID, "Implement the payment retry queue", "sdk-cli")
    i.user(1100, "Task: implement a retry queue for failed payments, with tests.")
    for ago, path in ((1000, "src/payments/queue.ts"), (820, "src/payments/client.ts"), (600, "test/queue.test.ts")):
        i.tool(ago, "Edit", {"file_path": f"{shop}/{path}"}, 90_000 + (1100 - ago) * 150, took=3)
    i.bash(430, "npm test -- queue", "Run the queue tests", 171_000, took=40)
    i.pr(300, 128, "acme/shop")
    i.text(250, "PR #128 is open. Running the full suite before reporting back.", 188_000, "tool_use")
    for ago, path in ((200, "src/payments/backoff.ts"), (130, "test/backoff.test.ts")):
        i.tool(ago, "Edit", {"file_path": f"{shop}/{path}"}, 193_000, took=2)
    i.bash(48, "npm test", "Run the full test suite", 204_000, inp={"timeout": 600_000})
    i.cost(2.18, 312, 41, 1100)

    c = Session(CHECK, shop, "feat/checkout-v2", OPUS, WORK_UUID, "Review the checkout API diff", "sdk-cli")
    c.user(900, "Task: adversarial review of the checkout API diff.")
    c.bash(860, "git diff main...feat/checkout-v2 --stat", "Show the changed files", 38_000, took=2)
    for ago, path in ((780, "src/api/checkout.ts"), (640, "src/api/cart.ts"), (520, "src/api/errors.ts")):
        c.tool(ago, "Read", {"file_path": f"{shop}/{path}"}, 40_000 + (900 - ago) * 180, took=1)
    c.bash(420, "npm test -- checkout", "Run the checkout tests", 121_000, took=35, error=True)
    c.tool(260, "StructuredOutput", {"estado": "pregunta"}, 139_000, took=0)
    c.cost(1.64, 0, 0, 900)

    d = Session(LOOP, shop, "fix/inventory-flake", SONNET, WORK_UUID, "Fix the flaky inventory test", "sdk-cli")
    d.user(800, "Task: make test/inventory.test.ts stop failing at random.")
    d.tool(720, "Read", {"file_path": f"{shop}/test/inventory.test.ts"}, 33_000, took=1)
    d.tool(600, "Edit", {"file_path": f"{shop}/test/inventory.test.ts"}, 47_000, took=2)
    for k, ago in enumerate((420, 300, 190, 90)):
        d.bash(ago, "npx vitest run inventory", "Run the inventory test", 70_000 + k * 9_000, took=22, error=True)
    d.text(30, "Still failing with the same assertion. Running it once more.", 104_000, "tool_use")
    d.cost(0.93, 18, 7, 800)

    e = Session(EXPLORE, shop, "feat/checkout-v2", HAIKU, WORK_UUID, "Map every caller of PriceService", "sdk-cli")
    e.user(1500, "Task: list every caller of PriceService with file and line.")
    for k, ago in enumerate((1470, 1440, 1400, 1360)):
        e.tool(ago, "Grep", {"pattern": f"PriceService\\.{['quote', 'total', 'tax', 'refund'][k]}"},
               20_000 + k * 8_000, took=2)
    e.tool(1262, "StructuredOutput", {"estado": "terminado"}, 58_000, took=0)
    e.cost(0.11, 0, 0, 1500)

    a = Session(API_ERR, shop.replace("shop", "support"), "main", SONNET, PERSONAL_UUID,
                "Summarize last week's support tickets", "claude-desktop", "default")
    a.user(700, "Group last week's tickets by cause and draft a summary.")
    a.tool(660, "Read", {"file_path": "tickets/2026-w02.csv"}, 61_000, took=1)
    a.bash(560, "python3 group_by_cause.py", "Group the tickets by cause", 83_000, took=14)
    a._add("assistant", 410, isApiErrorMessage=True, message={
        "id": "msg_err", "model": "<synthetic>", "role": "assistant", "stop_reason": "stop_sequence",
        "content": [{"type": "text", "text": "API Error: 529 overloaded_error"}]})

    k = Session(DOCS, shop.replace("shop", "docs"), "docs/api-v2", OPUS, PERSONAL_UUID,
                "Update the public API reference", "cli", "default")
    k.user(1300, "Update the API reference for the new checkout endpoints.")
    for ago, path in ((1200, "reference/checkout.md"), (900, "reference/cart.md")):
        k.tool(ago, "Edit", {"file_path": f"docs/{path}"}, 44_000 + (1300 - ago) * 60, took=3)
    k.bash(700, "npm run docs:build", "Build the docs site", 78_000, took=30)
    k.pr(600, 57, "acme/docs")
    k.text(540, "The reference is updated and PR #57 is open. Do you want a migration guide too?", 82_000)
    k.cost(0.88, 140, 22, 1300)
    return o, sub, i, c, d, e, a, k


RESULTS = {
    CHECK: ("pregunta", "Expired carts currently return 404, but the plan says clients must be able to tell an "
                        "expired cart from a missing one. Which do you want?\n\n"
                        "A) 410 Gone for expired carts (recommended: explicit, but the mobile client needs a "
                        "one-line change)\n"
                        "B) Keep 404 and add an error code in the body (no client change, easier to miss)\n\n"
                        "Everything else in the diff looks right; one test fails until this is decided."),
    EXPLORE: ("terminado", "11 callers of PriceService in 6 files; two of them still use the deprecated total()."),
}

FAKE_PS = """#!/bin/sh
claude_args() {
  echo "claude -p tarea --output-format json --session-id %(IMPL)s --model sonnet"
  echo "claude -p tarea --output-format json --session-id %(LOOP)s --model sonnet"
  echo "claude --resume %(ORCH)s"
}
case "$*" in
  *ppid=*) claude_args | awk '{ printf "%%d 1 %%d %%s\\n", 4100 + NR, 380000 + NR * 90000, $0 }' ;;
  *pid=*) claude_args | awk '{ printf "%%d %%s\\n", 4100 + NR, $0 }' ;;
  *) claude_args ;;
esac
""" % {"IMPL": IMPL, "LOOP": LOOP, "ORCH": ORCH}

STUBS = {
    "ps": FAKE_PS,
    "claude": "#!/bin/sh\nexit 0\n",
    "vm_stat": "#!/bin/sh\necho 'Mach Virtual Memory Statistics: (page size of 16384 bytes)'\n"
               "echo 'Pages free: 120000.'\necho 'Pages inactive: 210000.'\n",
    "sysctl": "#!/bin/sh\ncase \"$*\" in\n  *memsize*) echo 17179869184 ;;\n  *pressure*) echo 1 ;;\n"
              "  *) echo 'total = 2048.00M  used = 512.00M  free = 1536.00M' ;;\nesac\n",
    "pgrep": "#!/bin/sh\nexit 1\n",
    "osascript": "#!/bin/sh\nexit 0\n",
    "terminal-notifier": "#!/bin/sh\nexit 0\n",
    "pbcopy": "#!/bin/sh\ncat >/dev/null\n",
}

CONFIG = """[[cuenta]]
nombre = "personal"
config_dir = "~/.claude"
color = "azul"
comando = ["claude"]

[[cuenta]]
nombre = "work"
config_dir = "~/.claude-work"
color = "naranja"
comando = ["claude"]

[avisos]
activo = false
"""


def build(home):
    """Writes the whole demo HOME and returns the environment to run jAIv in it."""
    personal, work = home / ".claude", home / ".claude-work"
    for folder, uuid_, plan, oauth_file in ((personal, PERSONAL_UUID, "Max", home / ".claude.json"),
                                            (work, WORK_UUID, "Team", work / ".claude.json")):
        folder.mkdir(parents=True)
        oauth_file.write_text(json.dumps({"oauthAccount": {"accountUuid": uuid_, "planDisplayName": plan}}))
        # the demo sessions run in bypass: a PreToolUse hook keeps the «bypass sin guard» alert off the screenshots
        (folder / "settings.json").write_text(json.dumps(
            {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]}]}}))

    shop = "/home/alice/code/acme-shop"
    o, sub, i, c, d, e, a, k = sessions(shop)
    slug = "-home-alice-code-acme-shop"
    for s in (o, a, k):
        s.write(personal / "projects" / slug)
    for s in (i, c, d, e):
        s.write(work / "projects" / slug)
    subagents = personal / "projects" / slug / ORCH / "subagents"
    sub.write(subagents, f"agent-{SUB}")
    (subagents / f"agent-{SUB}.meta.json").write_text(json.dumps(
        {"agentType": "Explore", "description": "Find webhook handlers", "model": HAIKU}))

    runs = work / "runs"
    runs.mkdir()
    (runs / "padres.tsv").write_text("".join(
        f"{iso(ago)}\t{ORCH}\t{sid}\t{role}\t{shop}\t{work}\n"
        for ago, sid, role in ((1500, EXPLORE, "explorar"), (1100, IMPL, "implementar"),
                               (900, CHECK, "checker"), (800, LOOP, "implementar"))))
    for sid, (state, answer) in RESULTS.items():
        f = runs / f"{sid}.jsonl"
        f.write_text(json.dumps({"session_id": sid, "is_error": False,
                                 "structured_output": {"estado": state, "respuesta": answer}}) + "\n")
        ago = 260 if sid == CHECK else 1260
        os.utime(f, (NOW - ago, NOW - ago))

    (home / ".config/jaiv").mkdir(parents=True)
    (home / ".config/jaiv/config.toml").write_text(CONFIG)

    def reset(hours):  # same shape as /usage: "Jan 15 3pm"
        t = time.localtime(NOW + hours * 3600)
        return f"{time.strftime('%b', t)} {t.tm_mday} {t.tm_hour % 12 or 12}{'am' if t.tm_hour < 12 else 'pm'}"

    state = home / ".local/state/jaiv"
    state.mkdir(parents=True)
    (state / "uso.json").write_text(json.dumps({
        "personal": {"ts": time.time(), "extra": "", "limites": [["5h", 34, reset(3)], ["semana", 58, reset(70)]]},
        "work": {"ts": time.time(), "extra": "", "limites": [["5h", 72, reset(2)], ["semana", 91, reset(30)]]}}))

    stubs = home / "bin"
    stubs.mkdir()
    for name, script in STUBS.items():
        (stubs / name).write_text(script)
        (stubs / name).chmod(0o755)

    return {"HOME": str(home), "PATH": f"{stubs}:/usr/bin:/bin", "TERM": "xterm-256color",
            "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8", "TZ": os.environ.get("TZ", "UTC")}


def run_in_pty(env, args, keys=(), seconds=2.5, rows=H):
    """Runs jAIv in a W×rows pseudo-terminal, types `keys` and returns everything it wrote."""
    pid, fd = pty.fork()
    if pid == 0:
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, W, 0, 0))
        os.execve(sys.executable, [sys.executable, "-I", str(REPO / "jaiv"), *args], env)
    out = bytearray()

    def read(duration):
        end = time.time() + duration
        while time.time() < end:
            if select.select([fd], [], [], 0.05)[0]:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    return False
                if not chunk:
                    return False
                out.extend(chunk)
        return True

    alive = read(seconds)
    mark = 0
    for key in keys:
        mark = len(out)
        os.write(fd, key.encode())
        alive = read(1.2)
    if alive and args[:1] not in (["arbol"], ["doctor"]):
        os.write(fd, b"q")
        read(1.0)
    os.close(fd)
    os.waitpid(pid, 0)
    # the panel repaints every 0.25 s: with keys, only what was drawn after the last one counts
    return out[mark:].decode("utf-8", "replace").replace("\r\n", "\n")


def last_frame(output):
    """The panel repaints from the top 4 times a second: of the full frames, keep the one with the fewest
    blinking borders (the latest if they tie)."""
    frames = [f.split("\x1b[J")[0] for f in output.split("\x1b[H")[1:] if "\x1b[J" in f]
    return min(reversed(frames[1:] or frames), key=lambda f: f.count("\x1b[7;"))


SCREENSHOTS = (  # name, jaiv arguments, keys, title in English, title in Spanish
    ("cards", [], [], "jaiv", "jaiv"),
    ("families", [], ["g", "z"], "jaiv — families (g), compact (z)", "jaiv — familias (g), compacto (z)"),
    ("map", [], ["m"], "jaiv — map (m)", "jaiv — mapa (m)"),
    ("lanes", [], ["l"], "jaiv — lanes (l)", "jaiv — carriles (l)"),
    ("prs", [], ["p"], "jaiv — PRs (p)", "jaiv — PRs (p)"),
    ("activity", [], ["t", "t", "t", "t"], "jaiv — activity (t)", "jaiv — actividad (t)"),
    ("accounts", [], ["a"], "jaiv — accounts (a)", "jaiv — cuentas (a)"),
    ("detail-question", [], ["1"], "jaiv — detail", "jaiv — detalle"),
    ("quick-view", [], [" "], "jaiv — quick view (Space)", "jaiv — vista rápida (Espacio)"),
    ("tree", ["arbol"], [], "jaiv arbol", "jaiv arbol"),
    ("doctor", ["doctor"], [], "jaiv doctor", "jaiv doctor"),
)
LANGUAGES = (("en", "-en", "en_US.UTF-8"), ("es", "", "es_CL.UTF-8"))  # code, file suffix, locale

# What a screen reader says about each capture, in its own language: (<title>, <desc>)
DESCRIPCIONES = {
    "cards": {
        "en": ("jAIv cards view with one card per agent",
               "A grid of cards, one per Claude Code agent, each with its repo and branch, state, last message, context "
               "use and cost. A tray at the top lists the one worker that needs the user, with its question, and a line "
               "below flags an agent stuck in a loop. The header shows plan usage for two accounts."),
        "es": ("Vista de tarjetas de jAIv, una por agente",
               "Una grilla de tarjetas, una por agente de Claude Code, cada una con su repo y rama, estado, último mensaje, "
               "uso de contexto y costo. Una bandeja arriba lista el único worker que necesita al usuario, con su pregunta, "
               "y una línea debajo avisa de un agente atrapado en un bucle. El encabezado muestra el uso del plan de dos cuentas.")},
    "families": {
        "en": ("jAIv families view, compact cards grouped under their orchestrator",
               "Compact cards grouped as a tree: an orchestrator session with its subagent and four headless workers "
               "under it, and two unrelated sessions in a separate group. Each compact card shows state, role, model and account."),
        "es": ("Vista de familias de jAIv, tarjetas compactas bajo su orquestador",
               "Tarjetas compactas agrupadas como un árbol: una sesión orquestadora con su subagente y cuatro workers "
               "headless debajo, y dos sesiones sin relación en un grupo aparte. Cada tarjeta compacta muestra estado, rol, modelo y cuenta.")},
    "map": {
        "en": ("jAIv swarm map of an orchestrator and its agents",
               "A diagram with the orchestrator at the top and its four workers and one subagent in a row below, "
               "connected by lines. Each box shows the agent's state: working, waiting with a question, looping, done. "
               "Two sessions with no family sit in a separate group underneath."),
        "es": ("Mapa del enjambre de jAIv, un orquestador y sus agentes",
               "Un diagrama con el orquestador arriba y, en una fila debajo, sus cuatro workers y un subagente, unidos por "
               "líneas. Cada caja muestra el estado del agente: trabajando, esperando con una pregunta, en bucle, terminado. "
               "Dos sesiones sin familia quedan en un grupo aparte, más abajo.")},
    "lanes": {
        "en": ("jAIv lanes view, a timeline per agent",
               "One horizontal lane per agent over a 30-minute window ending at a vertical rule marked now. Markers on the "
               "lanes show tools, requests, launches by the orchestrator, a question, failed commands, a delivered result "
               "and opened pull requests. A legend runs along the bottom."),
        "es": ("Vista de carriles de jAIv, una línea de tiempo por agente",
               "Un carril horizontal por agente en una ventana de 30 minutos que termina en una regla vertical marcada «ahora». "
               "Los marcadores de los carriles muestran herramientas, peticiones, lanzamientos del orquestador, una pregunta, "
               "comandos fallidos, un resultado entregado y PRs abiertos. Una leyenda recorre la parte de abajo.")},
    "prs": {
        "en": ("jAIv list of pull requests opened by the agents",
               "A table of the two pull requests that the visible agents opened, with time, number, repository, the agent "
               "that opened each one, that agent's current state and the PR link."),
        "es": ("Lista de PRs que abrieron los agentes en jAIv",
               "Una tabla con los dos pull requests que abrieron los agentes visibles: hora, número, repositorio, el agente "
               "que abrió cada uno, el estado actual de ese agente y el enlace al PR.")},
    "activity": {
        "en": ("jAIv activity feed of every agent, newest first",
               "A single list of recent events from all agents, newest at the top: tool calls, prompts, assistant messages, "
               "a final answer and opened pull requests. Each line has the time, the agent's short id and its kind."),
        "es": ("Registro de actividad de todos los agentes en jAIv, lo más nuevo primero",
               "Una sola lista con los eventos recientes de todos los agentes, lo más nuevo arriba: llamadas a herramientas, "
               "prompts, mensajes del asistente, una respuesta final y PRs abiertos. Cada línea trae la hora, el id corto del agente y su tipo.")},
    "accounts": {
        "en": ("jAIv accounts view with plan usage and memory",
               "A table with one row per account: plan, weekly and 5-hour usage with reset times, agents by state, how many "
               "workers each account orchestrates and tokens in the last 24 hours. Below, per-account detail and the memory "
               "used by each running Claude process."),
        "es": ("Vista de cuentas de jAIv con uso del plan y memoria",
               "Una tabla con una fila por cuenta: plan, uso semanal y de 5 horas con sus reinicios, agentes por estado, "
               "cuántos workers orquesta cada cuenta y tokens de las últimas 24 horas. Debajo, el detalle por cuenta y la "
               "memoria que usa cada proceso de Claude en ejecución.")},
    "detail-question": {
        "en": ("jAIv detail of a worker that asked a question",
               "The detail of one worker whose final answer is a question: the question comes first, in full, with two "
               "options and a recommendation, followed by tabs (steps, turns, conversation, prompt, command) and the list of the "
               "worker's steps with their duration. A column of compact cards sits at the right."),
        "es": ("Detalle en jAIv de un worker que hizo una pregunta",
               "El detalle de un worker cuya respuesta final es una pregunta: la pregunta va primero, completa, con dos "
               "opciones y una recomendación, y después las pestañas (pasos, turnos, conversación, prompt, comando) y la lista de "
               "pasos del worker con su duración. Una columna de tarjetas compactas queda a la derecha.")},
    "quick-view": {
        "en": ("jAIv quick view under the cards",
               "The cards grid with a panel at the bottom previewing the selected worker: its role, short id, account, "
               "state, last message and the keys to reply, stop, relaunch its brief or copy the resume command."),
        "es": ("Vista rápida de jAIv bajo las tarjetas",
               "La grilla de tarjetas con un panel abajo que previsualiza al worker seleccionado: su rol, id corto, cuenta, "
               "estado, último mensaje y las teclas para responder, detenerlo, relanzar su brief o copiar el comando de reanudar.")},
    "tree": {
        "en": ("Output of jaiv arbol, a tree of orchestrator, workers and subagents",
               "Plain text tree. The orchestrator is at the top with its first prompt; below, indented, its subagent and "
               "its four workers, each with account, model, state, time since its last activity and its latest tool call."),
        "es": ("Salida de jaiv arbol, un árbol de orquestador, workers y subagentes",
               "Árbol en texto plano. El orquestador va arriba con su primer prompt; debajo, con sangría, su subagente y sus "
               "cuatro workers, cada uno con cuenta, modelo, estado, tiempo desde su última actividad y su última herramienta.")},
    "doctor": {
        "en": ("Output of jaiv doctor, a check of what jAIv detects on this machine",
               "A checklist: Python version, claude on the PATH, the config file, the two signed-in accounts with their "
               "transcripts and guard hooks, the delegator log, and the settings snippet that enables the alerts hook."),
        "es": ("Salida de jaiv doctor, un chequeo de lo que jAIv detecta en esta máquina",
               "Una lista de verificación: versión de Python, claude en el PATH, el archivo de configuración, las dos cuentas "
               "con sesión iniciada con sus transcripts y hooks de guarda, el registro del delegador y el fragmento de "
               "settings que activa el hook de alertas.")},
}
ANIMACION = ("cards", "families", "map", "lanes", "detail-question")  # frames of the animated demo, in order
ANIMACION_TEXTOS = {
    "en": ("jAIv animated demo: cards, families, swarm map, lanes and the detail of a worker's question",
           "A loop through five jAIv views on made-up data: the card grid with the things that need the user, the "
           "families tree, the swarm map, the lanes timeline and the detail of a worker that asked a question."),
    "es": ("Demo animada de jAIv: tarjetas, familias, mapa del enjambre, carriles y el detalle de una pregunta de un worker",
           "Un ciclo por cinco vistas de jAIv con datos inventados: la grilla de tarjetas con lo que necesita al usuario, "
           "el árbol de familias, el mapa del enjambre, la línea de tiempo de carriles y el detalle de un worker que hizo una pregunta.")}


def chrome():
    """A Chrome or Chromium to rasterise the SVGs with, if there is one (optional)."""
    candidates = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "google-chrome", "chromium"]
    return next((c for c in candidates if shutil.which(c) or Path(c).exists()), None)


def to_png(browser, svg):
    size = re.search(r'width="(\d+)" height="(\d+)"', svg.read_text())
    with tempfile.TemporaryDirectory(prefix="jaiv-chrome-") as profile:
        subprocess.run([browser, "--headless", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={profile}",
                        f"--window-size={size[1]},{size[2]}", f"--screenshot={svg.with_suffix('.png')}",
                        svg.resolve().as_uri()], capture_output=True, timeout=60)


def captura(name, lang, text, rows, title):
    """The SVG of one capture: `title` on the window bar, its description for screen readers."""
    return to_svg(text, W, rows, title, *DESCRIPCIONES[name][lang])


def animacion(lang, frames):
    """The animated SVG: frames is name → (text, window title), shown in the order of ANIMACION."""
    return to_animated_svg([frames[n] for n in ANIMACION], W, H, *ANIMACION_TEXTOS[lang])


def screenshots():
    out_dir = REPO / "docs/screenshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    browser = chrome()
    frames = {lang: {} for lang, _, _ in LANGUAGES}  # idioma → nombre → (texto, título de la ventana)
    for (name, args, keys, *titles), (lang, suffix, locale) in ((s, l) for s in SCREENSHOTS for l in LANGUAGES):
        title = titles[0] if lang == "en" else titles[1]
        with tempfile.TemporaryDirectory(prefix="jaiv-demo-") as tmp:
            home = Path(tmp).resolve()
            env = {**build(home), "LANG": locale, "LC_ALL": locale}
            if args:
                text = run_in_pty(env, args, rows=H)
                rows = None  # plain output: as tall as it is
            else:
                text = last_frame(run_in_pty(env, ["--sin-uso"], keys))
                rows = H
            # doctor and the tree print full paths: show them as the user would see them
            text = text.replace(str(home), "~")
            if name == "doctor":
                text = text.replace("~/bin/", "/usr/local/bin/")
            (out_dir / f"{name}{suffix}.svg").write_text(captura(name, lang, text, rows, title))
            frames[lang][name] = (text, title)
            if browser:
                to_png(browser, out_dir / f"{name}{suffix}.svg")
            print(f"docs/screenshots/{name}{suffix}.svg")
    for lang, suffix, _ in LANGUAGES:
        (out_dir / f"demo{suffix}.svg").write_text(animacion(lang, frames[lang]))
        print(f"docs/screenshots/demo{suffix}.svg")


def main(argv):
    if argv == ["--screenshots"]:
        screenshots()
        return
    if argv:
        sys.exit(__doc__.strip())
    with tempfile.TemporaryDirectory(prefix="jaiv-demo-") as tmp:
        env = build(Path(tmp).resolve())
        subprocess.run([sys.executable, "-I", str(REPO / "jaiv"), "--sin-uso"], env=env)


if __name__ == "__main__":
    main(sys.argv[1:])
