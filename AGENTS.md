# openpets-notify — agent rules

Read `README.md` first: it explains what the project is, how to set it up, how
the files are laid out, and the OpenPets CLI. This file only holds the rules.

## Plugin rules

- No tool that stops or shuts down the OpenPets app, because the pet is shared
  with other tools. `pet_stop_animation` only ends an animation.
- Tool descriptions must not mention the product name ("Cage"), "VM" or "guest".
- Descriptions tell the model to reuse the `thread_id` from the first
  `pet_notify`, so that one task updates one bubble.
- Errors (CLI missing, pet not running) return `isError: true` with a clear hint.
- `server.py` uses only the Python 3 standard library.

## Workflow

- `openpets-notify/` in this repo is the source of truth. For every change:
  bump `version` in `extension.json` and `VERSION` in `server.py` (they must
  match; a test checks this), then run the tests, copy the folder into
  `~/.local/share/plugin-drafts/openpets-notify/`, run `plugin_validate` and
  run `plugin_submit_draft`.
- `hooks/` is the source of truth for the pet hooks. After changing it, run
  the tests, copy `pet-signal.py` and `pet_signal/*.py` to `~/.claude/hooks/`
  (the folder too) and keep `~/.claude/settings.json` in
  line with `settings-snippet.json`. Merge hook entries; never overwrite the
  user's other settings.
- `mcp__computer__run_command` runs on the user's Mac. It can check the
  OpenPets CLI, but it can't read or write the drafts folder.

## Testing on the real pet

- Every test bubble gets `ttl_seconds` and is cleared afterwards. OpenPets has
  no "clear all".
- When the hooks are installed, don't call the `pet_*` tools by hand during
  normal work, because that fights the hooks. Put questions for the user in
  the last paragraph of a reply, so the Stop hook catches them.

## Hook constraints

- The hook must never fail or block Claude, and must print nothing on stdout.
  A PermissionRequest hook that prints a decision would answer the permission
  prompt for the user.
- No long-running background process. The user turned this down. Detached
  processes are only for short delayed steps, and those are cancelled with the
  `seq` token in the state file.
- Hook runs of one session can overlap (the user can approve a permission
  prompt while the PermissionRequest hook is still talking to the pet). Each
  run, and each delayed step, holds the session's lock file
  (`~/.claude/hooks/state/pet-<session>.json.lock`) while it reads, acts and
  saves. The wait is capped at `LOCK_WAIT` (7 s), then the hook runs anyway.
- Timing has to fit the 15 s hook timeout, or Claude Code kills the hook before
  it saves. Each call to the pet gets at most `CALL_TIMEOUT` (3 s), and one run
  at most `RUN_BUDGET` (6 s) in total; a call that fails or times out ends the
  run, and the state is still saved. `LOCK_WAIT` is longer than `RUN_BUDGET`
  so runs keep their order, and `LOCK_WAIT` + `RUN_BUDGET` + startup stays
  under 15 s (a test checks this against `settings-snippet.json`). A bubble's
  thread is saved as soon as `pet_notify` returns.
- Claude runs tools in parallel, so a permission prompt is ended only by its own
  tool. PermissionRequest has no `tool_use_id`; the hook keeps a `pending`
  list of hashes of tool name + input, and PostToolUse/PostToolUseFailure
  remove theirs. A denied tool gets neither, so `PostToolBatch` clears what's
  left.
- Esc (interrupt) fires no hook, not even Stop. The `Notification` hook
  (matcher `idle_prompt`, ~60 s after Claude stops) tidies up when the phase
  isn't `idle`, i.e. Stop never ran. Loops also get `LOOP_TTL` (600 s) as a
  backstop. Whether `idle_prompt` comes after an interrupt isn't documented;
  check it on the real pet.
- The pet is shared by all sessions. Urgent waits (a permission prompt or
  AskUserQuestion: Claude is blocked) set `urgent_at` in the session's state,
  saved before the first call to the pet. While another session's
  `urgent_at` is under `URGENT_MAX` (600 s) old, a session that isn't urgent
  itself skips its animations (`handlers.yield_pet`); bubbles are still shown.
  A question at the end of a reply is not urgent (the user may take their
  time): it plays `waiting` for `BRIEF` (4 s), like `jumping`, and nothing
  brings it back later. The user chose this on 2026-11-29.
- Dragging the pet leaves it idle, and OpenPets doesn't report that. Tool
  events send the current loop again once it's `REFRESH_EVERY` (10 s) old.

## Status

- v0.1.2. v0.1.1 was tested end to end on the real pet on 2026-11-28. The bubbles'
  "Open Cage" button (v0.1.2) was tested on the real pet on 2026-11-28. The
  permission prompt hook is still being tested. On 2026-11-29 it was fixed so
  that a quick approval no longer leaves the "Needs your OK" bubble and the
  `waiting` loop up (overlapping hook runs; see Hook constraints). Bubble
  titles start with the project name (2026-11-29, not yet seen on the real pet).
- A marketplace PR is optional (the plugin is macOS only). See README →
  Publishing.
