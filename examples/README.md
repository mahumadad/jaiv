# Example: `delegate`, a delegating launcher

`delegate` runs a headless Claude Code worker under a second account and records who launched it, so jAIv can draw
orchestrator → worker families. It is optional: jAIv works without it (families then show subagents only).

Its prompt and output are in Spanish, like the jAIv UI.

## Setup

Requirements: `zsh`, `jq`, `uuidgen` and `claude` in your `PATH`.

```sh
cp examples/delegate ~/.local/bin/delegate
CLAUDE_CONFIG_DIR=~/.claude-work claude auth login   # sign in with the second account, once
```

| Variable | Default | Meaning |
|---|---|---|
| `DELEGATE_CONFIG_DIR` | `~/.claude-work` | Config folder of the account that runs the workers |
| `DELEGATE_PERMISSION_MODE` | `acceptEdits` | `--permission-mode` for workers. `bypassPermissions` lets them run anything without asking; only use it with your own guard hooks in place |

```sh
delegate implementar -C ~/code/app "Add a retry to the payment client, with tests"
delegate reply <session_id> -C ~/code/app "Use option B"
```

## The `padres.tsv` format

jAIv reads `<config_dir>/runs/padres.tsv`, so any launcher that writes it gets the same family views.
One tab-separated line per task or reply, appended **before** the worker starts:

| # | Field | Example |
|---|---|---|
| 1 | Timestamp, ISO 8601 UTC | `2026-01-15T14:03:09Z` |
| 2 | Parent session id (`CLAUDE_CODE_SESSION_ID`), or `sin-padre` if launched outside Claude | `11111111-2222-3333-4444-555555555555` |
| 3 | Worker session id | `66666666-7777-8888-9999-000000000000` |
| 4 | Role (free text); `reply` marks a follow-up turn | `implementar` |
| 5 | Working directory | `/home/alice/code/app` |
| 6 | Optional: config folder of the worker's account | `/home/alice/.claude-work` |

## Worker results

When a turn ends, append one JSON line to `<config_dir>/runs/<worker_session_id>.jsonl`: the output of
`claude -p --output-format json`. jAIv reads from the last line:

- `is_error`: the worker shows as `error`.
- `structured_output.estado`: `terminado` (done), `pregunta` (has a question) or `bloqueado` (blocked).
- `structured_output.respuesta`, or `result`: the text shown in the card and the detail view.

## Replying from the panel

The `r` key runs `delegate reply <id> -C <dir> <message>`. To use another launcher, set it in
`~/.config/jaiv/config.toml`:

```toml
[delegador]
responder = ["my-launcher", "reply", "{sid}", "-C", "{dir}", "{mensaje}"]
```
