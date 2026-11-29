# Plan: a standalone pet that runs inside Cage

Status: idea / plan only. No code yet. Written on 2026-11-28.

**Main finding so far:** Cage can't draw a plugin overlay outside its window
(see open question 1). So this pet can only be an addition to OpenPets for
use inside Cage, not a replacement.

## Goal

A desktop pet that shows what Claude is doing (thinking, working, waiting for
you, done, failed), like the current OpenPets setup, but:

- with nothing to install on the Mac: no OpenPets app, no CLI, no socket;
- running entirely inside the Cage environment, as one plugin with
  `target: "workspace"`, so no confirmation is needed for each call and no
  `commands` permission;
- with the same tools for Claude (`pet_notify`, `pet_clear`, `pet_animate`,
  `pet_stop_animation`, `pet_ping`), so existing habits and hooks carry over.

## The key building block: a floating view

According to the plugin guide, a plugin can provide a sandboxed HTML view, and
`"presentation": "floating"` opens it as a **draggable, translucent floating
overlay** (220–720 px wide, 100–720 px high, resizable with `ui/resize`).
That's the pet's "window". The view can:

- call its own plugin's MCP tools (`tools/call`), including tools only the
  view can see (`_meta.ui.visibility: ["app"]`);
- save a small state with `ui/setState` (64 KiB, kept when it's reopened);
- get theme changes (`ui/themeChanged`) and visibility changes
  (`ui/visibilityChanged`);
- show a host toast with `ui/notify`.

It **cannot** use the network, `localStorage`, Workers, `eval`, or inline
scripts. All JavaScript goes in separate `.js`/`.mjs` files next to the HTML.

## Architecture

```
 Claude Code hooks ──write──▶  state files  ◀──read── MCP server (workspace)
 (pet-signal.py)              ~/.local/state/          │  ▲
                              <plugin>/sessions/*.json │  │ tools/call
 Claude (model) ──tools/call──▶ MCP server ──write──▶  │  │ (polling, app-only)
                                                       ▼  │
                                                 floating view (HTML/JS/SVG)
                                                 draws the pet, plays animations,
                                                 shows bubbles
```

Three parts, all inside the Cage environment:

1. **MCP server** (`server.py`, Python standard library, like now). It
   keeps the pet's state in JSON files and serves:
   - the model-facing tools: the same names and arguments as openpets-notify, so
     it's a drop-in replacement. They write to the state instead of calling a CLI;
   - one app-only tool, `pet_get_state(since)`, that the view polls. It
     returns what the pet should show now, plus a version number so nothing is
     sent when nothing changed;
   - app-only tools for the user's clicks, e.g. `pet_dismiss(thread_id)`.
2. **Floating view** (`view/index.html`, `view/pet.mjs`, `view/sprites/`).
   It polls `pet_get_state` about once a second while visible (paused on
   `ui/visibilityChanged: false`), plays the matching animation, and draws
   bubbles. All timing, like "wave for 3 s, then loop waiting", lives here.
3. **Hook script** (a new backend for `hooks/pet_signal/pet.py`). Instead of calling MCP
   tools over HTTP with the token from `~/.claude.json`, it just writes the
   session's state file. No network, no auth, much faster, and it can't hang.

### Why polling

The view can call tools but can't be pushed to: the host sends it only theme
and visibility events. Polling a small, cheap tool is the simplest reliable
option. One call a second, which returns almost nothing when unchanged, should
be negligible (to be measured, see open questions).

### State model

One file per Claude session (as the hooks do today), e.g.

```json
{ "session": "29cf…", "phase": "waiting", "since": 1795836117.3,
  "bubble": { "thread_id": "…", "title": "Needs your OK", "status": "waiting",
              "text": "Bash: npm test", "expires": 1795836717 },
  "override": { "animation": "jumping", "mode": "once", "until": 1795836121 } }
```

- `phase` comes from the hooks: idle, review, running, waiting or failed. `done`
  shows as a short `jumping` override, then idle.
- `override` comes from `pet_animate` (explicit animations from Claude), with an
  optional TTL.
- Bubbles come from `pet_notify` or the hooks, keep `thread_id` so they update
  in place, and expire by `ttl_seconds`.
- **Several sessions:** the server merges them and shows the most urgent
  one: urgent wait (permission prompt, AskUserQuestion) > failed > running >
  review > done > idle. A question at the end of a reply isn't urgent: it
  plays `waiting` briefly, like `done`. With OpenPets the hooks already hold
  the pet during an urgent wait by reading each other's state files, but
  otherwise the last session to animate wins. This makes it general.
- Stale sessions (no update for e.g. 30 min, or whose process has exited) are
  dropped, so a crashed session doesn't leave the pet stuck on "running".

## What gets simpler than the OpenPets version

| Today (OpenPets) | Standalone |
|---|---|
| Hook makes HTTP calls to the `computer` endpoint with a token from `~/.claude.json` | Hook writes a local JSON file |
| Detached process + `seq` token for "wave, then waiting" | View handles the sequence with timers |
| Dragging the pet replaces its loop; the hook re-sends every 10 s | The host moves the overlay; the view keeps its animation |
| Needs the OpenPets app and CLI on the Mac; macOS only | Works wherever Cage runs |
| `local` target: each call goes to the Mac | `workspace` target: runs next to the session |
| Sessions overwrite each other, except that an urgent wait holds the pet | The most urgent session wins |

## What gets worse (the main trade-off)

**The pet lives inside the Cage window.** OpenPets floats over every app on
the Mac, so you see the pet while working in something else. That was the
reason for this project. A floating view is confirmed to stay inside the Cage
window (see open question 1), so it's only visible while Cage is on screen.
Ways to soften this, to be checked:

- `ui/notify` toasts: do they reach macOS notifications when Cage isn't in
  front? Unknown.
- Sound for "needs your OK": does the view's sandbox allow `<audio>`, and does
  Cage audio reach the Mac speakers? Unknown.
- Keep both: the standalone pet for "inside Cage", and openpets-notify as an
  optional second output for people who have OpenPets (the hook writes the state
  file *and*, if configured, calls OpenPets).

So the standalone pet is a nice-to-have that complements OpenPets rather than
replacing it, unless Cage adds native overlay windows.

## Art and animation

- Original artwork only. Don't copy OpenPets' sprites or character.
- Same animation names as now, so tools and hooks don't change: `idle`,
  `review` (thinking), `running`, `running-left`/`-right`, `waving`, `waiting`,
  `jumping`, `failed`.
- Format: small SVG sprite sheets or pixel-art PNG/WebP strips, animated with
  CSS `steps()`. No inline scripts are needed for that, and it's cheap.
- Transparent background inside the view. However, Cage always draws its own
  header bar on a floating overlay (icon, title, drag handle, collapse and
  close buttons; `FloatingPluginView` in Cage's `ui/src/plugin-view.jsx`), and
  the overlay is dragged by that header. So it will look like a small pet
  window, not a bare pet. Use theme tokens (`ink`, `accent`, `paper`) for
  bubbles so they work in light and dark.
- Bubble above the pet. The view calls `ui/resize` to grow while a bubble is
  shown and shrinks back to the minimum size (220×100) afterwards.
- Click the pet: dismiss the bubble (`pet_dismiss`). Optional: a small menu to
  mute, hide or pick a character, saved with `ui/setState` or a setting.

## Settings (`contributes.settings`)

- `character` (choice): which sprite set.
- `bubbles` (choice): `attention-only` (default, like now) / `all` / `off`.
- `done-bubble-after` (string, seconds): default 30.

## Testing

- Python unit tests for the server, as in `tests/test_server.py`: tool
  validation, state merging across sessions, expiry, version numbers.
- The view's state → animation logic as a pure `.mjs` module, tested with Node
  (`node --test`), separate from the DOM.
- Hook backend tests: feed recorded hook payloads, check the state files.
- Manual checks in Cage: drag, theme switch, two sessions, the permission
  prompt, reopening the view.

## Milestones

1. **Spike (½ day):** scaffold a workspace plugin with a floating view that
   shows a placeholder sprite and polls a tool that reads one hand-written JSON
   file. Answer the remaining open questions below before going further
   (question 1 is already answered).
2. **Pet view:** sprites, animations, bubbles, resizing, theme.
3. **Server:** state files, the model tools (same API as openpets-notify),
   merging sessions, tests.
4. **Hooks:** a state-file backend for `hooks/pet_signal/`, with OpenPets output
   optional; update `hooks/settings-snippet.json`.
5. **Polish:** settings, a second character, README section, version 0.1.0
   draft.

## Open questions (answer in the spike)

1. Is the floating overlay visible outside the Cage window, or when the
   workbench is minimised? This decides whether the plugin replaces or
   complements OpenPets.
   *Observation on 2026-11-28:* the user found that the `system-status`
   plugin's floating overlay (v0.2.1, by the Cage developers) can no longer
   be dragged outside the Cage window. They remember it could be dragged out
   when they installed it earlier. Neither the plugin guide nor the plugin's
   description mentions leaving the window. The plugin catalog was updated
   during the session (02:42 → 03:55 UTC), so Cage may have changed this. That
   isn't confirmed. Until it is, assume the overlay stays inside the window, so
   this plugin complements OpenPets rather than replacing it.
   **Answered (Cage `main` at `fc506d35`, 2026-11-26): no.** The overlay is an
   `<aside>` inside the workbench page (`FloatingPluginView`,
   `ui/src/plugin-view.jsx`), moved with CSS `translate3d`. Every drag, key
   move and resize is clamped to the viewport with a 12 px margin
   (`clampFloatingPosition`, `ui/src/plugin-floating-state.mjs`). The macOS app
   (`desktop/Cage.swift`) has a single `NSWindow` with one full-size
   `WKWebView`, and no panels or extra windows. Installing the older
   `system-status` 0.2.0 build confirmed this in practice: it also stays inside
   the window. So the standalone pet can only add to OpenPets, unless Cage
   adds native overlay windows.
2. Can the floating view open automatically when Cage starts, or does the user
   have to open it each time? Does it stay open across session switches?
3. Does it keep running (and polling) when it's hidden or the sidebar is
   closed? What does `ui/visibilityChanged` report?
4. How fast and how cheap is a view → `tools/call` round trip? Is 1 s
   polling fine?
5. Where can a workspace MCP server read and write files without the `files`
   permission? Is `~/.local/state/<plugin>/` OK, or should state go somewhere
   else?
6. Does `ui/notify` reach macOS notifications? Can the view play sound?
7. If both plugins are installed, do tool names clash (`pet_notify` in both)?
   If so, rename or make them exclusive.
8. Plugin name: something neutral (e.g. `desk-pet`). Tool descriptions must
   not mention the product name, "VM" or "guest".
