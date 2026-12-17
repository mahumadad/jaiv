# Changelog

## Unreleased

### Changed
- Replying to an agent (`r`) now sends with `Enter`; you no longer type «si» to confirm. `Esc` cancels. `x` (stop) and `b`
  (relaunch the brief) still ask for the whole word.
- Removed the static screenshots nobody linked from `docs/screenshots` (the Spanish ones and the English cards, families, map, lanes,
  accounts, activity and doctor). `tools/demo.py --screenshots` now writes there only the four English captures the README shows
  (SVG, and PNG with Chrome) and the animated `demo*.svg`.

### Added
- `jaiv historial`: an opt-in local history of your sessions in SQLite (`[historial] activo = true`, `dias = 90`). The panel saves
  what each session did (times, models, tool names, token counts, states, delegation); never prompts, answers, tool arguments
  or output. Query it (`--comparar`, `--arbol`, `--uso`, `--desde`/`--proyecto`/`--proveedor`/`--cuenta`, `--json`), backfill it
  from the transcripts (`--indexar`), rebuild it (`--reconstruir`) or delete it (`--borrar --antes`/`--todo`). `jaiv doctor` has a
  history line. See "History" in the README.
- The README shows six real recordings of the panel (names anonymized), in English and Spanish, in `docs/screenshots/live-*.svg`.
- `--json` sessions carry `proveedor` (`"anthropic"`) and `padre_origen` (where the parent link came from).
- The families view marks a parent link that is only a guess (environment or process tree) with `≈`: on the branch
  connector when every card in the row is a guess, otherwise on the card's title. Rows are laid out exactly as before.
- The session detail shows the Claude Code version that wrote the transcript, and `jaiv doctor` the newest one seen next
  to the newest one jAIv was tested with.
- Internal: the panel finds sessions through a list of sources, and each session follower queues events (no text, no
  arguments) for a future history store.

### Fixed
- A config whose folder is a file counts as no config (as before), not as an unreadable one.
- A config file that exists but cannot be read (permissions) now turns the actions off, like a broken one.

## 0.2.0 — 2026-12-09

### Changed
- License is now MIT (was GPL-3.0).
- The source lives in `src/jaiv/`; the single-file `jaiv` is generated from it with `tools/amalgamar.py`
  and is byte-identical to what the modules contain. See `ARCHITECTURE.md`.
- The card grid keeps launch order by default, so a card no longer jumps when its state changes
  (`o` still cycles through state, cost, context and other orders).

### Added
- English UI with language selection.
- Remote machines over ssh.
- Orchestration metrics: context velocity, friction, wall time.
- `--version`, bash and zsh completions, and a man page.
- Lanes: a now marker, night shading and remembered zoom.
- Accounts header with provider mark, name and plan (read from `oauthAccount.planDisplayName`).
- `[costo] mostrar = false` hides every money figure, for subscription users.
- Read-only mode: `--solo-lectura` or `[acciones] activas = false`.
- CI on Linux and macOS, accessible screenshots, the `padres.tsv` spec.

### Fixed
- The needs-you tray trusts Claude Code's own session status, avoiding false alarms.
- The cost-per-hour rate is computed per session and is never negative.

### Security
- Only the account name is kept from process environments, never raw values.
- State folder is 0700 and its files 0600.
- Stopping a worker checks its start time as well as its pid.
- A config that fails to parse turns worker actions off.

## 0.1.0

- First public version.
