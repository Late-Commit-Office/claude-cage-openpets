# openpets-notify — Cage plugin plan

A Cage host plugin that lets Claude send progress notifications to the local
[OpenPets](https://github.com/alterhq/openpets) desktop pet. Target marketplace:
[Lee-xeo/cage-plugins](https://github.com/Lee-xeo/cage-plugins).

## Design

- **Kind:** `host`, `platforms: ["darwin"]` — OpenPets is macOS-only and its
  socket / MCP endpoint live on the host, not inside the Cage environment.
- **Transport:** shell out to the `openpets` CLI (default `~/.local/bin/openpets`,
  overridable via a `string` setting → env var). Permission: `commands`.
  Alternatives considered: HTTP MCP at `127.0.0.1:3001/mcp` (needs session +
  SSE handling) and the raw Unix socket (undocumented wire format).
- **Server:** `server.py`, Python 3 stdlib only, newline-delimited JSON-RPC on
  stdin/stdout, modelled on the `clock` plugin.

## Tools

| Tool | Args | Maps to |
|---|---|---|
| `pet_notify` | `title`, `text`, `status` (`running`\|`review`\|`done`\|`failed`\|`waiting`\|`message`), `thread_id?` | `openpets notify --title --status --text [--thread]` |
| `pet_clear` | `thread_id` | `openpets clear --thread` |
| `pet_animate` | `name` (idle, running-right, running-left, waving, jumping, failed, waiting, running, review), `once?` | `openpets animate <name> [--once]` |
| `pet_ping` | — | `openpets ping` |

Rules:
- No stop/shutdown tool — the pet is shared with other tools.
- Descriptions tell the model to reuse the `thread_id` from the first
  `pet_notify` so one task updates one bubble, and to clear it when done.
- Descriptions must not mention the product name, "VM" or "guest".
- Errors (CLI missing, pet not running) return `isError: true` with a clear hint.

## Files

```
extension.json  draft manifest (plugin.json for the marketplace PR)
i18n.json     description (+displayName) for all 15 UI languages
icon.svg
server.py
```

Unit tests are in `tests/`, outside the plugin folder so they don't ship with it.
Run them with `python3 -m unittest discover -s tests -v`. They use a fake CLI
through `OPENPETS_CLI` and never touch the real pet.

## Workflow

1. Build / change the plugin.
2. Validate it, bump `version` (X.Y.Z), and submit it to the user's Cage
   environment as a **draft plugin** for immediate testing — every new version.
3. Iterate on feedback; once stable, open a PR to cage-plugins (check whether
   darwin-only host plugins belong in `plugins/` or `targets/darwin-*/`).

## Draft workflow details

- Source of truth: `openpets-notify/` in this repo. Copy it into the Cage
  drafts dir `/home/alex29/.local/share/plugin-drafts/openpets-notify/`, then run
  `plugin_validate` and `plugin_submit_draft` (bump `version` in both
  `extension.json` and `VERSION` in `server.py` each time).
- Drafts use the newer `extension.json` manifest (`target: "local"`). The
  cage-plugins marketplace uses `plugin.json` (`kind: "host"`). Convert it
  when opening the PR.
- `mcp__computer__run_command` runs on the user's Mac. Use it to check the
  OpenPets CLI, but it can't read or write the drafts dir.

## Status

- v0.1.0 is installed in Cage and was checked end to end on 2026-11-28. Ping,
  notify, updating a bubble in place by `thread_id`, `jumping` and clear all
  worked on the real pet.
- Test rule: every test bubble gets `ttl_seconds` and is cleared afterwards.
  OpenPets has no "clear all" command.
- The user is trying the plugin out first. A marketplace PR is optional,
  since the plugin only works on macOS. If it happens, it needs `i18n.json`
  with all 15 languages and a `plugin.json` version of the manifest
  (`kind: "host"`).

## Facts verified on the user's Mac

- `~/.local/bin/openpets` is a symlink to
  `/Applications/OpenPets.app/Contents/MacOS/openpets-cli` and is not on PATH.
- `notify ... --thread UUID` prints the thread UUID and exits 0. With no
  `--thread`, it prints a new UUID. Extra flags: `--url`, `--button`, `--ttl`.
- `notify` accepts any `--status` value without error, so the plugin checks
  the status itself.
- `animate NAME [--loop|--once] [--ttl S]`, `stop-animation`, `ping` (prints `pong`).
