# jAIv

A TUI dashboard for [Claude Code](https://claude.com/claude-code): watch every session, its subagents and your headless workers, across multiple accounts, in one live panel.
*Pronounced "hive".*

[![Tests](../../actions/workflows/tests.yml/badge.svg)](../../actions/workflows/tests.yml)

> The interface is available in English and Spanish (`idioma` in the config, or your `LANG`). This README is in English; the
> screenshots show the English interface.

![Recording of the cards grid reordering with the o key: by state, cost, context, recent activity and age](docs/screenshots/live-cards-en.svg)

The animations in this README are real recordings of the panel running on two real accounts (read-only), with every
visible name (titles, projects, branches, commands, messages, PRs, ids, accounts) replaced by made-up ones before drawing.

## Why

If you run Claude Code in more than one terminal, with the desktop app, with headless workers or with more than one
account, you lose track: which session is waiting for you, which worker asked a question, who is stuck in a loop, how
much of each plan is left. jAIv reads what Claude Code already writes to disk and shows all of it at a glance. It
does not start, change or send anything unless you ask it to (see [Privacy](#privacy)).

## Features

**One card per agent.** Desktop, terminal and headless sessions, and subagents. Each card shows its repo and branch,
what it is doing now, its last message, context usage, cost, edited lines, PRs it opened and how it was launched.
A tray at the top, *Te necesitan* ("they need you"), lists the few things that need a human: a session waiting for a
permission, a question or a plan approval (Claude Code says so in `<config>/sessions/<pid>.json`), a pending
question, a worker that answered `pregunta`, `bloqueado` or `error`. A session that finished its turn is just *idle*
(also when it has shell commands running in the background): it does not go to the tray. An exhausted account is flagged on the usage line.
Health alarms (loops, stalled sessions, high context) go on a separate line.

![Recording of the tray at the top listing what needs you, and the ; shortcut that gives every card a letter to jump straight to its detail](docs/screenshots/live-tray-en.svg)

**Families.** When an orchestrator launches workers or subagents, jAIv groups them: `g` draws each family as a tree.

![Recording of cards grouped under their orchestrator with g, shrunk with z, and the tree view with t showing orchestrator, workers and subagents](docs/screenshots/live-families-tree-en.svg)

**Swarm map** (`m`) and **lanes** (`l`). The map shows each orchestrator over its children; lanes put every agent on a
timeline (tools, waits, questions, failures, PRs) that you can zoom from 30 minutes to 8 hours (jAIv remembers the zoom).
A vertical rule marks "now" at the right edge, and the empty part of the night (22:00–07:00, local time) is lightly shaded.

![Recording of the swarm map showing who launched whom, then the lanes timeline of each agent zoomed out to 2 and 8 hours](docs/screenshots/live-map-lanes-en.svg)

**Detail with the pending question.** Open any agent to see its steps, turns, conversation with its orchestrator,
prompts and the exact command running. If it is waiting for you, the question comes first, in full. On a terminal of 160
columns or more, a column of compact cards sits to the right of the detail, in the same order as the grid; click one to
open that agent.

![Detail of a worker that asked a question: the question comes first, in full, with two options, then the steps and tabs](docs/screenshots/detail-question-en.png)

![Recording of selecting a card, opening the quick view with Space, the detail with Enter and browsing its tabs](docs/screenshots/live-detail-en.svg)

**Accounts** (`a`). Any number of accounts, each with a letter and a color. Plan usage per account (5-hour and weekly
limits, with reset time), who orchestrates whom across accounts, and memory use of the Claude processes. Under the usage
line each account has a header: a colored glyph for its provider, its name and its plan (`✻ work · Claude Ultra`, read
from `oauthAccount.planDisplayName` in the account's `.claude.json`; `~/.claude` uses `~/.claude.json`). It never shows an e-mail
address or a real name, and an account without a readable plan shows no plan. Two accounts share one line when they fit;
otherwise each gets its own. If no account has a readable plan the header is left out.

![Recording of the accounts view with plan usage and memory, the list of PRs opened by agents, the activity feed and the help screen](docs/screenshots/live-accounts-help-en.svg)

**Orchestration metrics.** The header and each family title show tokens (input, cache and output, counted once per
response), the share spent by the orchestrator against its workers (amber above 60 %), cost and PRs. Under a family title:
tool failure rate, share of worker turns that came back with `pregunta` or `bloqueado`, replies per worker and API
errors. A card shows how long it has been waiting for you ("esperando 3m"), and the terminal tab title says
"N te esperan" while something needs you. Usage limits show a pace and "100 % en ~4h40", with a warning when that comes
before the reset (it uses the readings jAIv already keeps in `uso.tsv`). The context window is learned from automatic
compactions (`ventanas.json`) instead of a fixed table, and cards past half of it say how many turns are left.

**Session metrics.** The detail's *steps* tab ends with the numbers of that session (after the steps), each line only when it has something
to say: `ctx +12k/min · compacta en ~8 min` (growth of the context over the last 10 minutes, only while the session is working; a card past half of its window
shows it when it does not already say how many turns are left), cache read share (`caché 90% leída`; the card shows a dim
`caché 31%` on a session that re-creates its cache instead of reading it), what the context is made of since the last
compaction (tools, file reads, your prompts, replies and the compaction summary; by bytes), where the wall time went (`working · waiting for you ·
permission`, the last one estimated from tools that sat longer than a minute in a mode that asks), compactions per hour
with a `thrashing` warning when it compacted twice within 15 minutes, friction (`fricción 7: preguntas 2 · denegados 1 ·
errores 2`: questions it asked you, permissions denied count 3, whether by you, by auto mode's classifier or by Claude Code's safety check, and tool errors) next to the lines added and removed
(from Claude Code's own `cost-state`), and the PRs of that agent as merged / closed without merging / open (only with
`gh`). A card shows a dim `casi-loop ×2` when the same tool call repeats a second time, before the `LOOP` alarm at the
third. The header says `API n/d` instead of `≈$0 API` when no session has written cost data (the cost shown is the price
of the tokens as reported by Claude Code; it does not separate cached from uncached cost, because `cost-state` has only one
figure per model). None of this reorders cards.

**State at a glance.** Every state is a glyph, a color and a weight, always the three together, so color is never the only
signal (and with `NO_COLOR` set the glyph still tells them apart): `?` bold yellow needs you, `!` bold red alarm, `✗` bold
red failed, a spinner when working, `◑` waiting for subagents or background tasks, dim `○` waiting for your input, green
`✓` finished (it turns gray after 5 minutes and folds into `… N done` (`… N terminadas` in Spanish) after 15, without moving any other card),
`■` stopped, dim `☾` a `/loop` asleep between rounds (it does not count as waiting for you), dim `·` idle. Animation only
where it matters: the spinner, a slow blink on cards that need you and a 1.5 s flash when a card changes state; the
screen is repainted only when something changed. `[panel] tema = "claro"` or `"contraste"` (light background, high
contrast) changes the palette; the default is the usual one.

**Quick view and actions.** `Space` (or `i`) opens a panel under the cards with the selected session's pending question
(numbered options: only «1) …» lines of the last block; bullets are plain text), or its result, its PRs and what you can do; `↑ ↓` change session with it open. On a worker, `1`–`9`
send that option as the reply, `r` types a free reply (`Enter` sends it, `Esc` cancels) and `x` pressed twice within 2 s stops it. `y` copies the command
to resume the session (in its folder, with its account), `w` opens its last PR and, on a worker of a registered
launcher, `b` re-sends its original brief, the worker's first request, never a later reply (read from its transcript; the action is not offered when there is none).

![Quick view: the cards grid with a panel below previewing the selected worker's state and last message](docs/screenshots/quick-view-en.png)

**One line per session.** With `[resumen] cuenta = "work"` (a `[[cuenta]]` name) jAIv asks that account's `claude -p
--model haiku` for a one-line summary of each session, in the background, at most every 30 s per session and only if
its transcript changed, and at most 30 calls an hour per panel; it is cached in `~/.local/state/jaiv/resumen.json`, which
panels share (a session another panel already summarized with the same transcript is not asked again). It shows as
`≈ …` on the card. It summarizes the sessions of **all** accounts, using the configured account for every call. The call
runs without tools, MCP servers or skills, from jAIv's state folder, and the extract goes through stdin, not the command
line. Off unless configured; an account that does not exist or has no command is reported by `jaiv doctor`.

**Order and groups.** `d` groups cards by state or by folder (inside a group nothing moves unless its state changes,
and only in the state grouping that moves it to another group), `Space` folds every group but the selected one in the
grouped views (there `i` opens the quick view; click a title also folds), `+` / `-` show all or a few finished cards, `*` pins a card on top and `e` renames it (only inside
jAIv). These choices, and the lanes zoom, are saved in `~/.local/state/jaiv/panel.json`. Search takes prefixes: `a:` account, `s:` state (or
its group), `n:` name, `o:` origin (folder, branch, kind), e.g. `a:work s:input o:api`.

**More.** PRs opened by your agents (`p`), an activity feed (`t`), a history of alerts (`n`), desktop notifications
when something needs you, search and filters, and `jaiv arbol`, the orchestrator → worker → subagent tree for the last
hours (`jaiv arbol -w` keeps it live).

| | |
|---|---|
| ![PRs view: a table of the pull requests the agents opened, with the agent that opened each](docs/screenshots/prs-en.png) | ![Output of jaiv arbol: a text tree of an orchestrator, its subagent and its workers](docs/screenshots/tree-en.png) |

The four static screenshots above come with an SVG version (same name, `.svg`) with a title and a description for screen readers, and every
recording is an SVG too; all are in [docs/screenshots](docs/screenshots) (the Spanish recordings and demo without the `-en` suffix). The static
screenshots and the demo are generated from synthetic data (see [Tests and demo](#tests-and-demo)); the `live-*` recordings come from real
sessions, anonymized as described at the top.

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
update. You can also copy the single file anywhere in your `PATH`. `completions/jaiv.bash` and `completions/jaiv.zsh` complete the subcommands and flags: source the bash one,
and for zsh copy the file as `_jaiv` into a directory in your `$fpath` (or source it after `compinit`).
`man/jaiv.1` is the man page (`man ./man/jaiv.1`). The first time you run `jaiv` without a config,
in a terminal, it shows what it detects and asks before opening the panel.

```
jaiv                  live panel (activity in the last 30 minutes, or with a live process)
jaiv -m 120           same, over the last 120 minutes
jaiv --una            one snapshot, no interaction (add -g families, -z compact, -a accounts, -M map, -L lanes)
jaiv --sin-uso        do not run /usage; show only the saved reading if it is recent
jaiv --solo-lectura   read-only: r, x, b and the numbered options of the quick view do nothing (see "Read-only mode")
jaiv --json           this machine's sessions as JSON (version 1, see "Remote machines"); never runs /usage
jaiv responder <id> <text>   what the r key does on a worker, without asking (used over ssh)
jaiv detener <id>     what the x key does on a worker, without asking (used over ssh)
jaiv arbol [-w] [h]   orchestrator → workers → subagents tree for the last h hours (default 24)
jaiv historial        the local history of your sessions, if you turn it on (see "History")
jaiv doctor           what jAIv detects on this machine; offers to save a config.toml
jaiv hook             for a Claude Code hook (Notification, Stop): appends the event it gets on stdin (see below)
jaiv --version        print the version
```

## Configuration

Everything is optional. Without a config file, jAIv uses `~/.claude` plus every `~/.claude*` folder with a signed-in
account. To choose accounts yourself, create `~/.config/jaiv/config.toml` (or let `jaiv doctor` write one):

```toml
idioma = "en"                     # "en" or "es": the language of the whole interface (see below)

[[cuenta]]                       # one block per account
config_dir = "~/.claude"         # required: its CLAUDE_CONFIG_DIR (projects/, sessions/ and the identity live here)
nombre = "personal"              # label shown in the UI (default: "principal" for ~/.claude, else from the folder)
alias = "personal"               # overrides nombre, e.g. to show your e-mail instead
color = "azul"                   # azul, naranja, violeta, oliva, cafe or rosa (default: by order)
comando = ["claude"]             # command that runs /usage for this account (list or string)
proveedor = "anthropic"          # provider of the account, for its glyph in the header (default "anthropic")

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

[resumen]                        # optional: one-line summaries with Haiku; off unless "cuenta" is set
cuenta = "work"                  # name of a [[cuenta]]: its command runs `-p --model haiku --no-session-persistence`
activo = true

[panel]
tema = "oscuro"                  # oscuro (default), claro or contraste

[acciones]
activas = true                   # false (or `jaiv --solo-lectura`): read-only, see "Read-only mode" below

[historial]
activo = false                   # true: keep metadata of your sessions in ~/.local/state/jaiv/historial.sqlite3 (see "History")
dias = 90                        # days of events kept

[costo]
mostrar = true                   # false: no dollar amount anywhere (header, cards, detail, accounts, --json, --una); tokens stay

[umbrales]                       # optional: thresholds that used to be fixed (see "Thresholds" below)
loop_min = 3

[ventanas]                       # optional: context window per model, in tokens
"opus-5-5" = 1000000
```

**Read-only mode.** `[acciones] activas = false` in `config.toml`, or `jaiv --solo-lectura`, turns the three keys that act on
your agents off: `r` (reply), `x` (stop) and `b` (relaunch the brief), plus `1`–`9` in the quick view (they send an option as a
reply). Nothing is launched and no signal is sent; the footer, the detail and the quick view stop offering those keys and
say so if you press them. `jaiv responder` and `jaiv detener` exit with status 1 and a message, also when another jAIv calls
them over ssh, so an observer machine can be made harmless with that one setting. The mode fails closed: if
`config.toml` exists but cannot be parsed (broken TOML) or does not validate (a wrong value anywhere in it, for instance
`activas = "false"`, `activas = 0` or `acciones = false`), the actions stay off, and the config warning and `jaiv doctor` say
so. The only way to keep them on with a config that has an error elsewhere is to declare `[acciones] activas = true` (a real
boolean) in it; with unparseable TOML nothing can be read, so they are off whatever it says. Without a config file they are
on. `jaiv doctor` shows the mode. `c`, `y` and `w` (copy, open a PR) still work.

**Cost.** `[costo] mostrar = false` hides every amount in dollars: the `≈$… API` piece of the header, the cost on cards and
family titles, the accounts view, the `costo` of `--json` (it becomes `null`) and `--una`; the sort by cost is skipped by `o`.
Tokens stay visible. The cost per hour in the header never goes below zero: when a session leaves the window or its cost
starts over, that drop is not counted as negative spending.

**Language.** `idioma = "es"` or `"en"` in `config.toml` wins. Without it, jAIv looks at `LC_ALL`, `LC_MESSAGES` and `LANG`
(the first one that is set): a value starting with `es` gives Spanish, anything else gives English. With none of them set it
is Spanish, as it always was. An invalid `idioma` is reported by `jaiv doctor` and the detection from `LANG` is used. It
covers the panel, `--una`, `--help`, `jaiv doctor`, the alerts and the messages of every subcommand. Config keys, view
names used as arguments and the subcommands (`responder`, `detener`, `arbol`) keep their Spanish names. Worker states
that come from a launcher's own output are shown as it wrote them unless jAIv knows them.

**Thresholds and context windows.** `[umbrales]` sets the limits jAIv used to hard-code. A `[[cuenta]]` can override any of
them for its own sessions with an inline table (`umbrales = { loop_min = 5 }`) or a sub-table (`[cuenta.umbrales]`); the
account's value wins over the global one, which wins over the default. A wrong value (or an unknown name) is reported by
`jaiv doctor` and that one key keeps its default; the others still apply.

| key | default | meaning |
|---|---|---|
| `loop_min` | `3` | identical tool calls in a row (integer ≥ 2) before `LOOP`; from the second repetition up to `loop_min − 1` shows the dim `casi-loop` |
| `ctx_alto` | `0.8` | share of the context window past which a card asks to compact (0 to 1) |
| `stall_s` | `300` | seconds without writing before a running session is flagged `¿colgado?` |
| `terminada_gris_s` | `300` | seconds after which a finished card turns from green to gray |
| `terminada_pliega_s` | `900` | seconds after which a finished card folds into `… N terminadas` |
| `ventana_ctx_s` | `600` | how far back the context speed (`+12k/min`) looks |
| `thrash_s` | `900` | two compactions closer than this are `thrashing` |
| `cache_bajo` | `0.5` | below this share of cache read the card marks the session (0 to 1) |
| `ventana_costo_s` | `600` | how far back the cost per hour of the header looks (global only: the header sums all accounts) |

`[ventanas]` maps a model name (as the card shows it, `opus-5-5`; a leading `claude-` is accepted) to its context window in
tokens. What you declare wins and is shown without the `≈`. Otherwise jAIv uses what it saw an automatic compaction
reach (`ventanas.json`), then a small table of measured models (the Opus, Fable and Sonnet 5 family and Opus 4.7 and 4.8: 1M; Opus 4.6: 200k) and, for any other
model, a conservative 200k that is never smaller than the context already seen (past 200k it counts as 1M, with `≈`).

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

## Remote machines

jAIv can show, and answer or stop, the sessions of other machines over ssh. Install jAIv on each one (it must be in the
non-interactive `PATH` of the ssh user) and add one block per machine:

```toml
[[maquina]]
nombre = "server"          # prefix shown on its cards, "server: ..." (default: the host part of ssh)
ssh = "user@host.example"  # required; use a key or agent: ssh runs with BatchMode, it never asks for a password
cada_s = 30                # seconds between readings (default 30); after a failure the wait doubles, up to 5 minutes
```

Every `cada_s` seconds, in the background, jAIv runs `ssh -o BatchMode=yes -o ConnectTimeout=5 -o ControlMaster=auto
-o ControlPath=<state>/ssh-%C -o ControlPersist=60 <ssh> jaiv --json` (15 s total timeout) and merges the sessions into
the panel: local ones first, then each machine in its own block, in the order of the config and of each session's
start. Nothing is reordered when a state changes. If a machine does not answer, a gray line says
`máquina X: sin conexión (reason)` and its cards keep the last reading. `r` and `x` on a remote worker run
`jaiv responder <id> <text>` and `jaiv detener <id>` there, over the same ssh. `jaiv doctor` lists the machines and
tests each one. A wrong type in a `[[maquina]]` block ignores only that machine, with the reason in `jaiv doctor` and in the
panel's message line. The remote user needs a POSIX shell (sh, bash, zsh): the command and your reply text travel quoted
through it. Inside an ssh session (`SSH_CONNECTION` or `SSH_TTY` set) alerts go to your terminal as an OSC 9
notification (plus a bell when the alert has a sound and `[avisos] sonido` is on) instead of
`terminal-notifier`/`osascript`.

### `jaiv --json`

One JSON object, schema version 1 (a reader must reject any other `version`):

| Key | Type | Meaning |
|---|---|---|
| `version` | int | always `1` |
| `ts` | number | epoch seconds of the snapshot |
| `cuentas` | list | `{nombre, uso}`; `uso` is `null` or `{ts, limites: [{nombre, pct, reinicia}], extra}` (only a saved, recent reading) |
| `sesiones` | list | one object per session or subagent seen in the window (see below) |

Each session: `id`, `nombre` (title), `cwd`, `rama`, `cuenta`, `tipo`, `estado`, `grupo` (0 needs you, 1 working,
2 waits for input, 3 finished, 4 idle), `alarmas` (list), `padre` (id or `null`), `familia` (root id or `null`),
`worker` (bool), `corriendo` (bool, a worker with a live process), `pregunta` (full pending question or `null`),
`final`, `accion`, `actividad` (epoch of the last write), `inicio` (epoch or `null`), `modelo`, `ctx` (tokens),
`costo` (API price or `null`), `prs` (list of PR numbers), `modo`, `proveedor` (who runs the session: `"anthropic"` for Claude Code), `padre_origen` (how `padre` was learned:
`native`, `registry`, `env` or `process`; `null` without a parent).
Keys may be added in version 1; none are removed.

With the machines feature, `ssh` is the second thing that leaves your machine.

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
| `o` `f` `/` | sort (cards start in launch order, so a card never moves when its state changes; then state, cost, context, recent, longest) · filter · search |
| `+` `-` `D` | in lanes: zoom (30 min, 2 h, 8 h) · `D` the whole day (24 h, each family together); in cards: all finished cards or fold the old ones |
| `d` | group by state ↔ by folder ↔ none |
| `Space` `i` | quick view of the selected card (`Space` folds the groups instead when cards are grouped; `i` always opens it) |
| in the quick view | `↑ ↓` change session · `1`–`9` send that option to a worker · `x` `x` stop it (twice within 2 s) · `Esc` closes |
| `y` `w` `b` | copy the resume command · open the last PR · re-send a worker's last brief |
| `*` `e` | pin a card on top · rename it locally |
| `u` | open the agent of the latest alert |
| `r` `x` `c` | reply to a worker (`Enter` sends, `Esc` cancels) · stop a worker (asks you to type `yes`) · copy the session id |
| in the detail | `Tab` `v` `l` next tab, `h` previous, `1`–`6` pick one, `↑ ↓` scroll |
| `?` `q` | help · quit |

Everything is also clickable with the mouse (if your terminal reports it).

## How families are detected

- **Subagents** (the `Agent` tool) come from the session's own transcript folder: no setup.
- **Any other `claude -p` / `claude --bg` child, with no launcher at all.** For every live `claude` process jAIv looks
  for its parent session: first the nearest `claude` ancestor in the process tree, then the `CLAUDE_CODE_SESSION_ID`
  in the child's environment (Claude Code sets it for the commands a session runs, so a child started from a session's
  Bash inherits its parent's id). The child's own id comes from `--session-id` / `--resume` in its arguments or, if it
  has neither, from `<config_dir>/sessions/<pid>.json`. These children are drawn in their parent's family, but they are
  not "workers": there is no `runs/` result to read, so their state comes from the transcript like any other session.
  It only works while the child process is alive. These links are guesses, so the families view draws their branch with `≈`
  instead of `─` (`├≈▶`), and `--json` says where each parent came from in `padre_origen`: `native` (subagent folder) and
  `registry` (`padres.tsv`) are certain; `env` is probable; `process` is the weakest.
- **Headless workers with results** need a launcher that leaves a trace in `<config_dir>/runs/padres.tsv`. If a row
  exists for a child, it wins over the process-based guess. The result of each turn goes to
  `runs/<worker session id>.jsonl` as the JSON that `claude -p --output-format json` prints; its
  `structured_output.estado` (`terminado`, `pregunta`, `bloqueado`) sets the worker's state.
- [`examples/delegate`](examples/delegate) is a small launcher that does exactly that. Use it, or make your own
  launcher write the same files.

### `padres.tsv`, the interface for other launchers

One tab-separated line per task or reply, appended **before** the worker starts (no header):

| # | Field | Example |
|---|---|---|
| 1 | Timestamp, ISO 8601 UTC | `2026-01-15T14:03:09Z` |
| 2 | Parent session id, or `sin-padre` if launched outside Claude | `11111111-2222-3333-4444-555555555555` |
| 3 | Worker session id | `66666666-7777-8888-9999-000000000000` |
| 4 | Role (free text); `reply` marks a follow-up turn | `implementar` |
| 5 | Working directory | `/home/alice/code/app` |
| 6 | Optional: config folder of the worker's account | `/home/alice/.claude-work` |

Lines with other column counts are ignored, and a row whose parent and worker are the same id is dropped.
The full specification (versions, how jAIv reads it, how to extend it) is in [`docs/padres-tsv.md`](docs/padres-tsv.md);
[`examples/README.md`](examples/README.md) has the details of the result files.

How a session is assigned to an account, in order: the `session-owner` line in its transcript, the live
`<config_dir>/sessions/<pid>.json`, the `CLAUDE_CONFIG_DIR` of its running process, the config folder in
`padres.tsv`, and the `projects/` folder it lives in (shown as `name?`). If none of those tells, it shows `?`.

## Similar tools

Other tools look at Claude Code sessions too. In short:

- **Agent view in Claude Code** (`claude agents`). Anthropic's own screen, built into Claude Code: it lists your
  background sessions by state and lets you reply to them. Per its documentation it does not list the subagents a
  session spawns as separate rows, nor interactive sessions open in other terminals until you background them.
  jAIv is read-only on your transcripts, draws subagents and headless workers in their orchestrator's family and spans
  several accounts. If you only use background sessions of one account, the built-in view may be all you need.
- **claudectl** ([docs.rs](https://docs.rs/crate/claudectl/latest)). A third-party terminal dashboard for several
  Claude Code sessions: it reads the same local files and `ps`, and offers actions from the dashboard such as
  jumping to a session's terminal. Its newer versions add features (approvals, budgets) that jAIv does not have.
- **ccmon**. The name is shared by several unrelated projects: some show usage and cost from session files or
  OpenTelemetry, others live session and subagent status. None of those listed groups headless workers launched from
  another account under their orchestrator.

What jAIv is for: many agents, with workers delegated to a second account, seen as families, and what needs a human
pulled to the top. This comparison rests on the other tools' public descriptions, not on running them side by side:
check their pages for what they do today.

## Needs-you signals and alerts

- **Agent view.** If your Claude Code has `claude agents --json`, jAIv runs it (at most every 10 s, with a 3 s limit,
  once per account) and uses it first: a session that reports `status: waiting` shows «te necesita» with its
  `waitingFor`, and its `name` (auto-generated by Claude Code) titles the card only as a last resort, when the transcript has neither a title nor a first request. If the command does not exist,
  fails or is slow, jAIv silently goes on without it. The output shape it expects is the one of Claude Code 2.1.x
  (`pid`, `cwd`, `kind`, `startedAt`, `sessionId`, `name`, `status`, `waitingFor`).
- **`jaiv hook`.** A Claude Code hook that appends each `Notification` and `Stop` event to
  `~/.local/state/jaiv/eventos.jsonl` (`{"ts", "sid", "evento", "tipo"}`), so the card says «te necesita» the moment
  Claude asks for a permission or input, instead of waiting for jAIv to guess from the transcript. It reads the hook's
  JSON from stdin, never fails (it always exits 0) and has no dependencies. jAIv never edits your settings: `jaiv doctor`
  prints the snippet to paste into the `settings.json` of each account:

  ```json
  {"hooks": {"Notification": [{"hooks": [{"type": "command", "command": "jaiv hook"}]}],
             "Stop": [{"hooks": [{"type": "command", "command": "jaiv hook"}]}]}}
  ```

  The hook JSON carries `session_id`, `hook_event_name` and, for `Notification`, `notification_type`. Those names were
  confirmed against the Claude Code 2.1.337 binary, not its documentation. Types that ask for something
  (`permission_prompt`, `worker_permission_prompt`, `agent_needs_input`, `elicitation_dialog`,
  `elicitation_url_dialog`) mark the card; `idle_prompt` and `agent_completed` do not. A mark ends when the session
  writes again, when a later event arrives for it, or after an hour.
- **Bypass without a guard.** A session running in `bypassPermissions` whose account (`settings.json`,
  `settings.local.json`) and project (`<cwd>/.claude/settings*.json`) declare no `PreToolUse` hook gets a red
  «bypass sin guard» on its card, in the health line and in `jaiv doctor`. jAIv only reads those files, and it says
  nothing when it cannot tell which account the session belongs to.

## History

Off by default (`activo = false`). With `[historial] activo = true` the panel also keeps a local history of what your sessions do, in
`~/.local/state/jaiv/historial.sqlite3` (SQLite; mode 0600, in a 0700 folder, with its `-wal`, `-shm` and `historial.lock`
files). It is the same data the panel already reads from the transcripts, normalized and kept after Claude Code deletes
them (it removes its own after 30 days by default): `dias = 90` (the default) keeps three months and older events are purged when the
database is opened and, while the panel stays open, once a day (at most once a day between all jAIv). `jaiv historial --indexar` applies it too when it opens the database (so a cron job that only indexes still purges) and, as a
command-line open, compacts the file after a purge that dropped more than a quarter of the events; the panel never does, so its
refresh does not freeze: free pages are reused by new events, and `--borrar` always compacts (it warns if something is reading the
history and the file could not be compacted).

**What it stores.** Ids and times, provider, account, the folder where each session started, model, CLI version, role,
tool names and their category (read, edit, shell, web, agent), event type and state (ok, error, denied, interrupted),
token counts, context size, durations, the percentages `/usage` reports for your plan, and who delegated to whom with how
sure jAIv is of it. It **never** stores the text of a prompt, an answer or the reasoning, a tool argument or output, a command, the path of an edited file,
a URL, the title of a session or the environment of any process; a test checks the bytes of the three files for them.
Size: about 450 KB per 1,000 events, indexes included (measured on 150,000 events of real transcripts). A heavy day is tens of
thousands of events, so with intense use expect on the order of 1 GB at 90 days; lower `dias` if that is too much.
Nothing leaves your machine: it opens no network connection.

Only one jAIv writes at a time (a non-blocking lock on `historial.lock`, taken for each write and not for the life of the panel,
so `--indexar` works while a panel is open: the panel skips its turn and keeps its events queued). `jaiv historial` (queries),
`jaiv doctor` and the read-only `--una` and `--json` open the file read-only: they never create it, migrate it or repair its
permissions (`doctor` only warns if they are not 0600/0700). A database written by a newer jAIv is opened read-only and
`jaiv doctor` says so.

```
jaiv historial                         sessions of the last 30 days: duration, model, tokens, tools, failures, final state
jaiv historial --desde 2026-12-01 --proyecto ~/dev/app --proveedor anthropic --cuenta work
jaiv historial --comparar modelo       by modelo, rol or proveedor, over --dias N days (default 30): tokens per session,
                                       duration, tool failure rate, % finished vs blocked, cache ratio
jaiv historial --arbol <id>            delegation tree of a session (an id prefix is enough), with origin and confidence
jaiv historial --uso                   plan usage per account over time
jaiv historial --indexar               read every transcript (read-only) into the history, resuming from a cursor per file
jaiv historial --reconstruir           rename the database to historial.sqlite3.old and index everything again
jaiv historial --borrar --antes 2026-06-01    delete older events and compact the file; --borrar --todo deletes the database, its
                                       -wal and -shm files and the .old ones that --reconstruir leaves
```

Add `--json` to any of them for JSON. Deleting the file by hand is always safe. WAL does not work on network folders.

## Privacy

jAIv only reads local files and opens no network connection of its own. The exceptions are the ssh you configure under `[[maquina]]` (see "Remote machines") and, if `gh` is installed, `gh pr view` for the PRs your agents opened (at most once a minute per PR, never for merged or closed ones; without `gh` nothing is asked); without them nothing is contacted.

- It reads each account's `projects/*/*.jsonl` transcripts (and their subagents), `sessions/*.json`, and
  `runs/` if you have a launcher. It lists processes with `ps` to know which sessions are alive and how much memory
  they use. It also reads `CLAUDE_CONFIG_DIR` and `CLAUDE_CODE_SESSION_ID` of each Claude process from the
  environment `ps -E` shows (macOS only); no other variable is looked at, and nothing is stored (the rest of the environment
  is dropped as soon as it is read). It reads each
  account's `settings.json` and `settings.local.json` and the project's `.claude/settings*.json` only to see whether a
  hook is declared; it never writes them.
- It runs `claude -p --no-session-persistence /usage` for each account every 5 minutes (no session is saved). That
  call is made by Claude Code, not by jAIv, and it is the only thing that leaves your machine. Turn it off with
  `--sin-uso` or `activo = false` under `[uso]`. It also runs `claude agents --json` for each account (local, see
  above); that one is not turned off by `--sin-uso`.
- It writes only to `~/.local/state/jaiv`, a folder only you can read (mode 0700, files 0600; an older folder that was open is
  fixed the next time jAIv writes there) (last usage reading, usage history, account history, observed context windows,
  your pins, names, groups, folded groups and lanes zoom in `panel.json`, the one-line summaries in `resumen.json`, a first-run marker; and, only if you
  turn on `[historial]`, `historial.sqlite3` with metadata of your sessions and never their text, see "History")
  and, if you say yes, `~/.config/jaiv/config.toml`. If you activate `jaiv hook`, that command also appends to
  `~/.local/state/jaiv/eventos.jsonl` (about 100 bytes per event); at 1 MB it moves to `eventos.jsonl.1`, replacing the previous
  one, so the pair never passes about 2 MB (delete them whenever you like; the panel reads only the last 64 KB).
- Keys that act outside jAIv (all of them off in read-only mode): `r` runs your reply command (by default `delegate reply`, with its output in
  `runs/reply-<id>.log`) once you press `Enter` on the message, and `x` sends `SIGTERM` to a running worker after asking, once it checks that the pid still has the same arguments and the same start time
  (`ps -o lstart=`), in case the pid was reused while the question was open (in the quick view the
  confirmation is pressing `x` twice within 2 s). `1`–`9` in the quick view send that option as a reply without asking:
  you chose it with a key. `b` re-sends a worker's last brief after you type `yes`; `x` also asks for the whole word. `w` opens a PR URL with `open` or
  `xdg-open`, and `y` copies to the clipboard.
- With `[resumen]` configured, for each session that changed (at most every 30 s per session) jAIv runs your account's
  `claude -p --model haiku --no-session-persistence --tools "" --strict-mcp-config --disable-slash-commands` (in jAIv's state folder) with a short extract of the session (its first request, last action
  and last message). That call is made by Claude Code and sends that extract to Anthropic, with that account. Off by
  default; it covers the sessions of every account, through the one account you configured, at most 30 calls an hour per
  panel; it writes only `resumen.json`.
- `JAIV_DEBUG=1` logs the keys you press to `~/.local/state/jaiv-teclas.log`. It is off by default.

## Known limitations

- The UI exists in English and Spanish only. Texts live in one table per language (`TEXTOS` in `jaiv`); a new language is
  a new dictionary with the same keys. Screenshots of the Spanish interface are the ones without the `-en` suffix.
- Old finished cards fold into `… N done` in the plain card grid (the grouped views have their own `+` / `-`);
  the families tree never folds. A `/loop` is recognized as asleep only when it slept with `ScheduleWakeup`.
- Claude Code's transcript format is not a public API. jAIv follows the format of the current release, and a future
  change may break a view until jAIv is updated.
- The `/usage` parser expects the English output (`Current session: 34% used · resets …`). Other formats show as
  "sin datos de uso".
- Transcripts do not carry the context window, so it is estimated (see `[ventanas]`): a model that is not in its table, that jAIv has not
  seen compact and that you did not declare counts as 200k until its context passes that. The cost shown is the API price of the tokens, not what a
  subscription charges. The wall-time split attributes to permissions only tools that sat for over a minute in a mode that
  asks; the real wait is not in the transcript.
- Tested on macOS. On Linux the code paths exist (memory from `/proc/meminfo`, `notify-send`, `wl-copy` or `xclip`)
  and the unit tests run there, but it has not been used on a real Linux desktop.
- Click-to-focus from a notification works with Terminal.app, iTerm, Ghostty, WezTerm and VS Code; elsewhere the
  notification still appears but does not bring the window forward.
- Mouse support depends on your terminal. In Terminal.app turn on *View → Allow Mouse Reporting*.
- Workers with results (state `pregunta`, `bloqueado`, reply with `r`) are only recognized if a launcher writes
  `padres.tsv`. Without one, a child is only linked to its parent while its process is alive, and the diagram of
  the detail view and `jaiv arbol` do not show it.
- The «bypass sin guard» alert only looks at the account's and the project's `settings.json` / `settings.local.json`.
  Hooks that come from plugins or from managed (enterprise) settings are not seen, so a session guarded that way is
  flagged anyway.
- Detecting a parent from the process environment needs `ps -E`, which macOS has; on Linux only the process tree is
  used. A terminal opened from a Claude Code session also inherits its `CLAUDE_CODE_SESSION_ID`, so a `claude` you
  start there can be drawn as that session's child.
- Whether the periodic `/usage` call counts against your plan's quota is unverified.

## Tests and demo

```sh
python3 -m unittest discover -s tests          # hundreds of tests, about 30 seconds (also run by CI on Ubuntu and macOS)
python3 tools/demo.py                          # the panel on synthetic data, in a throwaway HOME
python3 tools/demo.py --screenshots            # regenerate the static screenshots (English SVG, and PNG if Chrome is installed) and the animated demo*.svg
```

The tests build their own transcripts in temporary folders: they do not read your sessions or run `/usage`. The demo
does the same, and also replaces `ps` and the memory commands with stubs. `tools/ansi2svg.py` is the standard-library
converter from terminal output to SVG used for the screenshots. The synthetic demo it generates:

![Animated demo that loops through jAIv's views on made-up data: the cards, the families tree, the swarm map, the lanes timeline and a worker's question](docs/screenshots/demo-en.svg)

## License

License: MIT. See [LICENSE](LICENSE).
