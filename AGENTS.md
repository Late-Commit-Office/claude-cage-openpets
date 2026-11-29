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
- `hooks/` is the source of truth for the pet hooks. They don't change the
  plugin, so no version bump. After changing them, run the tests, copy
  `pet-signal.py` and `pet_signal/*.py` into `~/.claude/hooks/` (same layout),
  and keep `~/.claude/settings.json` in line with `settings-snippet.json`:
  merge hook entries, never overwrite the user's other settings. New hook
  events need a session restart.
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
  prompt for the user. Python 3 standard library only, like `server.py`.
- No long-running background process. The user turned this down. Detached
  processes are only for short delayed steps, and those are cancelled with the
  `seq` token in the state file.
- Hook runs of one session overlap (e.g. the user approves a prompt while the
  PermissionRequest hook is still talking to the pet). Each run and each
  delayed step holds the session's lock (`pet-<session>.json.lock`) while it
  reads, acts and saves, waiting at most `LOCK_WAIT` (7 s).
- Everything must fit the 15 s hook timeout, or Claude Code kills the hook
  before it saves: `CALL_TIMEOUT` (3 s) per call to the pet, `RUN_BUDGET`
  (6 s) per run, and `LOCK_WAIT` > `RUN_BUDGET` so runs keep their order. A
  test checks the sum against `settings-snippet.json`. A failed call ends the
  run, but the state is still saved. Save state before slow calls when other
  runs need it (a bubble's thread, `urgent_at`).
- Tools run in parallel, so only a prompt's own tool ends it. PermissionRequest
  has no `tool_use_id`, so `pending` holds hashes of tool name + input;
  PostToolUse/PostToolUseFailure remove theirs, and `PostToolBatch` clears
  denied ones (they get neither).
- Esc fires no hook, not even Stop. The `idle_prompt` Notification (~60 s
  after Claude stops) tidies up if Stop never ran; `LOOP_TTL` (600 s) is the
  backstop.
- The pet is shared by all sessions. Urgent waits (a permission prompt or
  AskUserQuestion: Claude is blocked) set `urgent_at`; while another session
  has one under `URGENT_MAX` (600 s) old, a session that isn't urgent skips
  its animations (`handlers.yield_pet`) but still shows its bubbles.
- User preferences (2026-11-29): a question at the end of a reply is not
  urgent; it plays `waiting` for `BRIEF` (4 s), like `jumping`, and nothing
  brings it back. Bubble time limits are in README → "How long things last";
  keep them unless the user asks.
- Dragging the pet leaves it idle, and OpenPets doesn't report that. Tool
  events send the current loop again once it's `REFRESH_EVERY` (10 s) old.

## Status

- Plugin v0.1.2. v0.1.1 was tested end to end on the real pet on 2026-11-28,
  and the "Open Cage" button (v0.1.2) the same day.
- Hook changes of 2026-11-29 pass the tests but haven't been seen on the real
  pet yet: quick approval clearing "Needs your OK"; project names in titles;
  a prompt staying open while parallel tools finish; a denied tool cleared by
  `PostToolBatch` (not documented); Esc tidied up by `idle_prompt` (not
  documented); an urgent wait holding the pet against another session; the
  brief closing-question `waiting`; the 3 s per-call limit being enough.
- Open: state and lock files in `~/.claude/hooks/state/` are never deleted.
- A marketplace PR is optional (the plugin is macOS only). See README →
  Publishing.
