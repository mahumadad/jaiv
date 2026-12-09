# jAIv

*Pronounced "hive".* A terminal viewer for [Claude Code](https://claude.com/claude-code) sessions: every agent, worker and account in one live panel.

> The interface is in Spanish. This README is in English.

![Cards view: one card per agent, with a tray of things that need you](docs/screenshots/cards.png)

## Why

If you run Claude Code in more than one terminal, with the desktop app, with headless workers or with more than one
account, you lose track: which session is waiting for you, which worker asked a question, who is stuck in a loop, how
much of each plan is left. jAIv reads what Claude Code already writes to disk and shows all of it at a glance. It
does not start, change or send anything unless you ask it to (see [Privacy](#privacy)).

## Features

**One card per agent.** Desktop, terminal and headless sessions, and subagents. Each card shows its repo and branch,
what it is doing now, its last message, context usage, cost, edited lines, PRs it opened and how it was launched.
A tray at the top, *Te necesitan* ("they need you"), lists the few things that need a human: a pending question,
a plan waiting for approval, a worker that answered `pregunta` or `bloqueado`, an exhausted account. Health alarms
(loops, stalled sessions, high context) go on a separate line.

**Families.** When an orchestrator launches workers or subagents, jAIv groups them: `g` draws each family as a tree.

![Families as a tree, compact cards](docs/screenshots/families.png)

**Swarm map** (`m`) and **lanes** (`l`). The map shows each orchestrator over its children; lanes put every agent on a
timeline (tools, waits, questions, failures, PRs) that you can zoom from 30 minutes to 8 hours.

![Swarm map](docs/screenshots/map.png)
![Lanes](docs/screenshots/lanes.png)

**Detail with the pending question.** Open any agent to see its steps, turns, conversation with its orchestrator,
prompts and the exact command running. If it is waiting for you, the question comes first, in full.

![Detail of a worker that asked a question](docs/screenshots/detail-question.png)

**Accounts** (`a`). Any number of accounts, each with a letter and a color. Plan usage per account (5-hour and weekly
limits, with reset time), who orchestrates whom across accounts, and memory use of the Claude processes.

![Accounts](docs/screenshots/accounts.png)

**More.** PRs opened by your agents (`p`), an activity feed (`t`), a history of alerts (`n`), desktop notifications
when something needs you, search and filters, and `jaiv arbol`, the orchestrator → worker → subagent tree for the last
hours (`jaiv arbol -w` keeps it live).

| | |
|---|---|
| ![PRs](docs/screenshots/prs.png) | ![Tree](docs/screenshots/tree.png) |

SVG versions of every screenshot are in [docs/screenshots](docs/screenshots). They are generated from synthetic data
(see [Tests and demo](#tests-and-demo)), never from real sessions.

## Install

Requirements:

- Python 3.11 or newer (standard library only, no packages).
- macOS or Linux, in a terminal with 256 colors and Unicode. Mouse support is optional.
- Claude Code (`claude`) installed and signed in.
- Optional: [`terminal-notifier`](https://github.com/julienXX/terminal-notifier) for clickable notifications on macOS
  (without it jAIv uses `osascript`, or `notify-send` on Linux).

```sh
git clone <this repository>
cd jaiv
./install.sh
```

`install.sh` copies `jaiv` to `~/.local/bin` (`JAIV_BIN_DIR` changes it) and runs `jaiv doctor`. Run it again to
update. You can also copy the single file anywhere in your `PATH`. The first time you run `jaiv` without a config,
in a terminal, it shows what it detects and asks before opening the panel.

```
jaiv                  live panel (activity in the last 30 minutes, or with a live process)
jaiv -m 120           same, over the last 120 minutes
jaiv --una            one snapshot, no interaction (add -g families, -z compact, -a accounts, -M map, -L lanes)
jaiv --sin-uso        do not run /usage; show only the saved reading if it is recent
jaiv arbol [-w] [h]   orchestrator → workers → subagents tree for the last h hours (default 24)
jaiv doctor           what jAIv detects on this machine; offers to save a config.toml
```

## Configuration

Everything is optional. Without a config file, jAIv uses `~/.claude` plus every `~/.claude*` folder with a signed-in
account. To choose accounts yourself, create `~/.config/jaiv/config.toml` (or let `jaiv doctor` write one):

```toml
[[cuenta]]                       # one block per account
config_dir = "~/.claude"         # required: its CLAUDE_CONFIG_DIR (projects/, sessions/ and the identity live here)
nombre = "personal"              # label shown in the UI (default: "principal" for ~/.claude, else from the folder)
alias = "personal"               # overrides nombre, e.g. to show your e-mail instead
color = "azul"                   # azul, naranja, violeta, oliva, cafe or rosa (default: by order)
comando = ["claude"]             # command that runs /usage for this account (list or string)

[[cuenta]]
nombre = "work"
config_dir = "~/.claude-work"
color = "naranja"
comando = ["claude-work"]        # default for ~/.claude-work: a command called claude-work (see below)

[uso]                            # plan usage, read with `claude -p --no-session-persistence /usage`
activo = true
cada_s = 300                     # seconds between readings

[delegador]                      # optional: the launcher of your workers (see "How families are detected")
registro = "~/.claude-work/runs"
responder = ["delegate", "reply", "{sid}", "-C", "{dir}", "{mensaje}"]   # what the r key runs

[avisos]
activo = true                    # desktop notifications
sonido = true

[memoria]
activo = true
cola = ["pgrep", "-f", "my-queue"]   # optional: the number of words it prints is shown as "cola N"
```

jAIv removes `CLAUDE_CONFIG_DIR` from the environment before it runs `comando`, so for any account other than
`~/.claude` that command must set it itself. The usual way is a one-line wrapper, here `~/.local/bin/claude-work`:

```sh
#!/bin/sh
CLAUDE_CONFIG_DIR="$HOME/.claude-work" exec claude "$@"
```

**Optional memory-gate hook integration.** jAIv shows RAM, swap and the memory of each Claude process on its own
(macOS and Linux). If you also run a hook that queues new launches while memory is low, jAIv can show how many are
waiting (`cola N`, and a line in the accounts view). It looks for a `hooks/mem-gate.sh` script inside an account's
config folder and counts the output of `pgrep -f "mem-gate.sh hook"`; use `cola` under `[memoria]` to count something
else. Without such a hook the piece is simply not shown.

With Python older than 3.11 there is no `tomllib`: use `~/.config/jaiv/config.json` with the same keys.

## Keys

| Key | Action |
|---|---|
| `↑ ↓ ← →`, `h j k`, wheel | move the selection |
| `Enter`, `v` | open the detail (`Enter` or `Esc` goes back) |
| `;` | jump: type the letter shown on a card to select it |
| `1`–`9` | go to an item of the *Te necesitan* tray |
| `m` `l` `p` `n` `a` | map · lanes · PRs · alerts · accounts and memory |
| `t` | cycle through all views |
| `g` `z` `s` | families · compact cards · split with an activity feed |
| `o` `f` `/` | sort · filter · search |
| `+` `-` | in lanes: zoom (30 min, 2 h, 8 h) |
| `u` | open the agent of the latest alert |
| `r` `x` `c` | reply to a worker · stop a worker · copy the session id |
| in the detail | `Tab` `v` `l` next tab, `h` previous, `1`–`6` pick one, `↑ ↓` scroll |
| `?` `q` | help · quit |

Everything is also clickable with the mouse (if your terminal reports it).

## How families are detected

- **Subagents** (the `Agent` tool) come from the session's own transcript folder: no setup.
- **Headless workers** need a launcher that leaves a trace. jAIv reads `<config_dir>/runs/padres.tsv`, a tab-separated
  file with one line per task: timestamp, parent session id, worker session id, role, directory and, optionally, the
  worker's config folder. The result of each turn goes to `runs/<worker session id>.jsonl` as the JSON that
  `claude -p --output-format json` prints; its `structured_output.estado` (`terminado`, `pregunta`, `bloqueado`)
  sets the worker's state.
- [`examples/delegate`](examples/delegate) is a small launcher that does exactly that, and
  [`examples/README.md`](examples/README.md) documents the format. Use it, or make your own launcher write the same files.
  Without any launcher, jAIv still works: you get every session and its subagents, but no worker families.

How a session is assigned to an account, in order: the `session-owner` line in its transcript, the live
`<config_dir>/sessions/<pid>.json`, the `CLAUDE_CONFIG_DIR` of its running process, the config folder in
`padres.tsv`, and the `projects/` folder it lives in (shown as `name?`). If none of those tells, it shows `?`.

## Privacy

jAIv only reads local files and does not open any network connection.

- It reads each account's `projects/*/*.jsonl` transcripts (and their subagents), `sessions/*.json`, and
  `runs/` if you have a launcher. It lists processes with `ps` to know which sessions are alive and how much memory
  they use. It also reads the `CLAUDE_CONFIG_DIR` of each Claude process from the environment `ps -E` shows; no other
  variable is looked at, and nothing is stored.
- It runs `claude -p --no-session-persistence /usage` for each account every 5 minutes (no session is saved). That
  call is made by Claude Code, not by jAIv, and it is the only thing that leaves your machine. Turn it off with
  `--sin-uso` or `activo = false` under `[uso]`.
- It writes only to `~/.local/state/jaiv` (last usage reading, usage history, account history, a first-run marker)
  and, if you say yes, `~/.config/jaiv/config.toml`.
- Two keys act outside jAIv, and both ask first: `r` runs your reply command (by default `delegate reply`, with its
  output in `runs/reply-<id>.log`) and `x` sends `SIGTERM` to a running worker.
- `JAIV_DEBUG=1` logs the keys you press to `~/.local/state/jaiv-teclas.log`. It is off by default.

## Known limitations

- The UI is in Spanish only. There is no translation layer yet.
- Claude Code's transcript format is not a public API. jAIv follows the format of the current release, and a future
  change may break a view until jAIv is updated.
- The `/usage` parser expects the English output (`Current session: 34% used · resets …`). Other formats show as
  "sin datos de uso".
- Context windows are estimated per model name (about 1M tokens, 200k for Haiku and one Fable model). The cost shown
  is the API price of the tokens, not what a subscription charges.
- Tested on macOS. On Linux the code paths exist (memory from `/proc/meminfo`, `notify-send`, `wl-copy` or `xclip`)
  and the unit tests run there, but it has not been used on a real Linux desktop.
- Click-to-focus from a notification works with Terminal.app, iTerm, Ghostty, WezTerm and VS Code; elsewhere the
  notification still appears but does not bring the window forward.
- Mouse support depends on your terminal. In Terminal.app turn on *View → Allow Mouse Reporting*.
- Workers are only recognized if a launcher writes `padres.tsv` (see above).
- Whether the periodic `/usage` call counts against your plan's quota is unverified.

## Tests and demo

```sh
python3 -m unittest discover -s tests          # 338 tests, about 5 seconds
python3 tools/demo.py                          # the panel on synthetic data, in a throwaway HOME
python3 tools/demo.py --screenshots            # regenerate docs/screenshots (SVG, and PNG if Chrome is installed)
```

The tests build their own transcripts in temporary folders: they do not read your sessions or run `/usage`. The demo
does the same, and also replaces `ps` and the memory commands with stubs. `tools/ansi2svg.py` is the standard-library
converter from terminal output to SVG used for the screenshots.

## License

GPL-3.0. See [LICENSE](LICENSE).
