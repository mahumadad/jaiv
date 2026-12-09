# `padres.tsv`: who launched which worker

`padres.tsv` ("parents" in Spanish) is the one file a launcher has to write for jAIv to draw headless workers under the
session that started them, tell their replies apart from new tasks and know which account runs them. It is the
interface between jAIv and any launcher: [`examples/delegate`](../examples/delegate) is the reference writer, and
jAIv's own reader is `filas_registro()` in the [`jaiv`](../jaiv) script.

Without it jAIv still works: subagents come from the transcripts and children of a live session from the process
tree (see [How families are detected](../README.md#how-families-are-detected)). What it adds is workers that are no
longer alive, their results and their account.

## Where it lives

- By default, `<config_dir>/runs/padres.tsv` of every account jAIv knows (`~/.claude/runs/padres.tsv`,
  `~/.claude-work/runs/padres.tsv`...) that has the file.
- `registro` under `[delegador]` in `~/.config/jaiv/config.toml` replaces that with one folder:
  `<registro>/padres.tsv`.
- With several files, jAIv reads all of them and sorts the rows by timestamp (rows with the same timestamp keep their
  order). With one file the rows are used in the order they are written.

The folder also holds the workers' results, `<worker session id>.jsonl` (see [examples/README.md](../examples/README.md)).

## Format

UTF-8 text. One row per line, fields separated by a single tab (`\t`), no header, no quoting and no escaping: a field
cannot contain a tab or a line break. Empty lines are ignored.

Rows are only appended, one per task or reply, **before** the worker starts, so the panel sees it from its first second.
Write each row with a single append of one complete line: a reader that catches a half-written line sees fewer columns
and ignores it.

## Columns

| # | Field | Example | How jAIv uses it |
|---|---|---|---|
| 1 | Timestamp, ISO 8601 UTC (`date -u +%FT%TZ`) | `2026-01-15T14:03:09Z` | Orders the rows, sets when each worker was launched and which rows `jaiv arbol` shows for the last N hours. An unreadable value counts as 1970: the row is still used, but it sorts first and falls outside any time window |
| 2 | Parent session id (`CLAUDE_CODE_SESSION_ID`), or `sin-padre` | `11111111-2222-3333-4444-555555555555` | The orchestrator the worker hangs from. `sin-padre` ("no parent") means it was launched outside a Claude session |
| 3 | Worker session id | `66666666-7777-8888-9999-000000000000` | The id of the worker's transcript (`--session-id`, or the one `--resume` continues) and of its result file `runs/<id>.jsonl` |
| 4 | Role, free text | `implementar` | Shown on the card as `worker <role>`. The value `reply` is special: it marks a follow-up turn of a worker that already exists |
| 5 | Working directory of the worker | `/home/alice/code/app` | The folder shown for the worker, and the one `r` (reply) passes to the launcher as `{dir}` |
| 6 | Optional: config folder of the worker's account | `/home/alice/.claude-work` | Tells jAIv which account the worker runs under. It must be an absolute path to the `config_dir` of an account jAIv knows: `~` is not expanded, and a path it does not know is ignored |

### Versions

| Version | Columns | Notes |
|---|---|---|
| 1 | 5 (fields 1 to 5) | Valid. The worker's account is then worked out from the other signals: its transcript's `session-owner`, `<config_dir>/sessions/<pid>.json`, the running process's `CLAUDE_CONFIG_DIR` and the `projects/` folder it lives in |
| 2 | 6 (fields 1 to 6) | What `examples/delegate` writes today. Adds the config folder |

Any other number of columns makes jAIv ignore the row, and so does a row whose parent and worker ids are equal (an
agent is not its own parent: the whole family would disappear).

## Rows, tasks and replies

- A row with a role other than `reply` is a **task**: it links the worker (column 3) to its parent (column 2). If a worker
  appears in several task rows, the panel takes parent, role and folder from the last one (`jaiv arbol` from the first),
  while the first one fixes where it sits in the views, so nothing moves when a worker is launched again. Launching a
  worker under a session id that already exists is best avoided.
- A `reply` row is the same worker receiving a new turn (`delegate reply <id> ...`). It does not change whose child the
  worker is. It marks the moment of the new turn, so a worker whose reply died without writing a result is shown as
  "turn without result" instead of keeping the previous answer, and it is counted in the family's replies and drawn as an
  arrow in the sequence diagram of the detail view. A reply launched from another terminal has `sin-padre` in column 2: it
  still belongs to the conversation.

## Examples

Rows jAIv reads (a six-column task, the same worker's reply, a five-column task and a launch from outside Claude; the
fields are separated by tabs):

```tsv
2026-01-15T14:03:09Z	11111111-2222-3333-4444-555555555555	66666666-7777-8888-9999-000000000000	implementar	/home/alice/code/app	/home/alice/.claude-work
2026-01-15T14:20:41Z	sin-padre	66666666-7777-8888-9999-000000000000	reply	/home/alice/code/app	/home/alice/.claude-work
2026-01-15T14:31:02Z	11111111-2222-3333-4444-555555555555	aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee	explorar	/home/alice/code/app
2026-01-15T15:02:17Z	sin-padre	bbbbbbbb-cccc-dddd-eeee-ffffffffffff	checker	/home/alice/code/api	/home/alice/.claude-work
```

Rows jAIv ignores (only four fields, a seventh field, and a worker that is its own parent):

```tsv ignored
2026-01-15T14:03:09Z	11111111-2222-3333-4444-555555555555	66666666-7777-8888-9999-000000000000	implementar
2026-01-15T14:03:09Z	11111111-2222-3333-4444-555555555555	66666666-7777-8888-9999-000000000000	implementar	/home/alice/code/app	/home/alice/.claude-work	extra
2026-01-15T14:03:09Z	11111111-2222-3333-4444-555555555555	11111111-2222-3333-4444-555555555555	implementar	/home/alice/code/app
```

`examples/delegate` writes its row with `print -r -- "$(date -u +%FT%TZ)<TAB>${CLAUDE_CODE_SESSION_ID:-sin-padre}<TAB>$child<TAB>$cmd<TAB>$dir<TAB>$CFG" >> "$CFG/runs/padres.tsv"`
(with real tabs, before it starts `claude`).

## Writing your own launcher

1. Generate the worker's session id yourself (`claude -p --session-id <uuid>`), so you can write the row before it starts.
2. Append the row (six columns) to `<config_dir>/runs/padres.tsv` of the account that runs the worker.
3. When the turn ends, append the JSON that `claude -p --output-format json` printed to `runs/<session id>.jsonl`
   (see [examples/README.md](../examples/README.md)).
4. For a follow-up use `claude -p --resume <id>` and append a `reply` row first.

## Extending it without breaking readers

jAIv accepts exactly 5 or 6 columns, so **adding a column makes every installed jAIv drop the row**: it would not break,
but the worker would vanish from the families. To carry more information:

- Do not change the meaning, order or format of columns 1 to 6, and never use a tab or a line break inside a field.
- Put anything new in a sidecar file next to it (for example `runs/<worker session id>.meta.json`) that readers can
  ignore, not in a new column.
- A new column in `padres.tsv` is only safe together with a jAIv release that reads it; this document lists the versions it
  accepts. Until then, treat 5 and 6 columns as the whole format.
- A new role is just a new word in column 4; only `reply` has a meaning of its own.

A tool that reads the file should follow the same rules as jAIv: split on tabs, take rows with 5 or 6 fields, drop the
ones whose parent and worker are equal, and skip everything else without failing.
