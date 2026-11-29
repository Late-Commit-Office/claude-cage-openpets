# openpets-notify

A Cage plugin that lets Claude show progress bubbles and animations on the
[OpenPets](https://github.com/alterhq/openpets) desktop pet. It comes with
optional Claude Code hooks, so the pet shows what Claude is doing without
Claude having to call anything.

macOS only, because OpenPets runs only on macOS.

## What you get

**Plugin tools** (`openpets-notify/`)

| Tool | What it does |
|---|---|
| `pet_notify` | Show or update a status bubble (`running`, `review`, `done`, `failed`, `waiting`, `message`). Reuse the returned `thread_id` to update the same bubble. Optional button (a web link, an app link like `opencode://`, or `file:///Applications/X.app` to bring that app to the front) and `ttl_seconds`. |
| `pet_clear` | Remove a bubble by `thread_id`. |
| `pet_animate` | Play an animation once or in a loop: `idle`, `running`, `running-right`, `running-left`, `waving`, `jumping`, `failed`, `waiting`, `review`. |
| `pet_stop_animation` | End the current animation. |
| `pet_ping` | Check that the pet is running. |

**Pet hooks** (`hooks/`, optional)

| Claude is… | The pet… |
|---|---|
| thinking | loops `review` |
| using tools | loops `running` |
| blocked on you (a terminal permission prompt or an AskUserQuestion prompt) | waves, then loops `waiting`, and shows a bubble; other sessions leave the pet alone meanwhile |
| done, with a question at the end of its reply | plays `waiting` for a few seconds and shows a bubble |
| done | jumps for a few seconds; shows a "Done" bubble if the task took 30 s or more |
| stopped after a failed step | plays `failed` and shows a bubble |

Bubbles only appear when you need to look. If you drag the pet somewhere
else, it goes back to its animation at the next tool call.

**Bubble titles** start with the project name, e.g. "my-app · Needs your OK",
so sessions in different projects can be told apart. The name is the folder
that holds `.git` above Claude's working folder (or the working folder itself
outside a repo). Set `PET_PROJECT_NAME` in the `env` block of a project's
`.claude/settings.json` to pick another name, or `PET_PROJECT_NAME=""` to
leave titles unprefixed.

**Open Cage button.** Each bubble has a button that brings Cage to the front
(a `file:///Applications/Cage.app` link, since Cage has no URL scheme; see
[alterhq/openpets#1](https://github.com/alterhq/openpets/issues/1)). Set
`PET_APP_URL` (and `PET_APP_BUTTON`) in the `env` block of
`~/.claude/settings.json` to point it elsewhere, or `PET_APP_URL=""` to turn it
off.

**How long things last.** A bubble goes away when its time is up, or as soon
as you send that session a new message. These are the current choices; they
are constants in `hooks/pet_signal/` and could become settings later.

| What | How long | Constant |
|---|---|---|
| "Needs your OK" and AskUserQuestion bubbles, and their `waiting` loop | 10 min | `QUESTION_TTL` in `handlers.py` |
| "Done", "Something went wrong" and closing-question bubbles | 30 min | `DONE_TTL` in `handlers.py` |
| `jumping`, `failed` and the closing question's `waiting` | 4 s | `BRIEF` in `handlers.py` |
| "Done" bubble shown only if the task took at least | 30 s | `DONE_BUBBLE_MIN` in `handlers.py` |
| `review` / `running` end on their own if no event re-sends them | 10 min | `LOOP_TTL` in `pet.py` |
| another session's urgent wait holds the pet for at most | 10 min | `URGENT_MAX` in `store.py` |

The urgent bubbles are shorter because they're for a decision you can make
right away; the others report finished work you may come back to later.

## Setting it up

You need:

- a Mac with [OpenPets](https://github.com/alterhq/openpets) installed and
  running. The plugin finds the CLI at `~/.local/bin/openpets` or inside
  `/Applications/OpenPets.app`. Otherwise, set the path in the plugin's
  "OpenPets CLI path" setting.
- Cage, with Claude Code running inside it.

Clone this repo inside Cage, start Claude Code in the repo folder, and paste:

> Set up the openpets-notify plugin from this repo in my Cage environment:
> 1. Check on my Mac (with run_command) that the OpenPets CLI exists at
>    `~/.local/bin/openpets` or in `/Applications/OpenPets.app`.
> 2. Copy `openpets-notify/` into my plugin drafts folder
>    (`~/.local/share/plugin-drafts/openpets-notify/`), then validate it and
>    submit it as a draft.
> 3. Once I've enabled it, call `pet_ping`, then show one test bubble with
>    `ttl_seconds` and clear it.
> 4. Install the pet hooks: copy `hooks/pet-signal.py` and the
>    `hooks/pet_signal/` folder to `~/.claude/hooks/`
>    and merge `hooks/settings-snippet.json` into `~/.claude/settings.json`,
>    keeping any hooks I already have. Then tell me to restart the session.

Leave out step 4 if you only want the tools.

After step 4, restart Claude Code (or resume with `claude --resume`) so it
loads the new hooks. You can check them with the `/hooks` command.

## Troubleshooting

- **`pet_ping` fails:** make sure the OpenPets app is open. If the CLI is
  somewhere unusual, set "OpenPets CLI path" in the plugin settings.
- **The pet doesn't react to Claude:** run `/hooks` and check that
  `pet-signal.py` is listed for all eight events in
  `hooks/settings-snippet.json`, then restart the session. The hook writes
  errors to stderr and never blocks Claude. If the pet takes more than 3 s to
  answer, the hook gives up on it for that event.
- **Two Claude sessions at once:** both drive the same pet. While one is
  blocked on you (a permission prompt or AskUserQuestion), the others don't
  change the animation, so the pet keeps waiting until you answer, or for at
  most 10 minutes. A question at the end of a reply doesn't hold the pet.
  Otherwise the most recent animation wins. Each session keeps its own bubble,
  titled with its project.
- **"Needs your OK" stays up after you approve:** the bubble is cleared when
  the approved tool finishes, because Claude Code sends no event at the moment
  you approve. For a long command (a test run, an install) it stays until that
  command is done. When Claude runs several tools at once, the bubble stays
  until every tool that needed your OK has finished; a denied tool counts as
  done once the whole batch is.
- **After pressing Esc the pet keeps waiting or running:** Claude Code runs no
  hook on an interrupt. About 60 s later its "idle" notification tells the hook
  that Claude stopped without finishing, and the hook clears the bubble and
  stops the animation. Typing a new message clears it at once. If that
  notification doesn't come, `review` and `running` end by themselves after
  10 minutes, so a single command running longer than that leaves the pet
  idle.

## Development

```
openpets-notify/   the plugin (copied into the Cage drafts folder)
  extension.json   manifest
  server.py        MCP server: Python 3 standard library, JSON-RPC over stdio
  icon.svg
hooks/
  pet-signal.py          the script Claude Code runs: reads the event, runs its handler
  pet_signal/            the hook's modules
    handlers.py          what each event does (the event table is at the top)
    pet.py               calls to the pet, loops and delayed animation steps
    bubbles.py           bubble text, project name in the title, Open Cage button
    reply.py             finding a question at the end of Claude's reply
    store.py             per-session state file and its lock
  settings-snippet.json  hook entries for ~/.claude/settings.json
tests/             unit tests (not shipped with the plugin)
  test_server.py   plugin tools and JSON-RPC protocol
  test_hook.py     hook helpers (e.g. finding the closing question) and
                   event sequences: overlapping runs, parallel tools, Esc,
                   sessions sharing the pet, time limits
docs/
  standalone-pet-plan.md  plan for a pet that runs inside Cage without OpenPets
```

Run the tests:

```
python3 -m unittest discover -s tests -v
```

The hook keeps one state file per Claude session in `~/.claude/hooks/state/`
(`pet-<session>.json`, plus a `.lock` file). Nothing deletes them yet; they're
small, and you can delete them while no Claude session is running.

None of the tests touch your real pet. The plugin tests point `OPENPETS_CLI` at a
fake CLI, and the hook tests replace the calls to the pet with a fake and keep
their state in a temporary folder.

How the plugin is built:

- It runs on the Mac (host side), because the OpenPets socket is there.
- It calls the `openpets` CLI and needs the `commands` permission. The OpenPets
  HTTP MCP endpoint was ruled out because it needs session and SSE handling.
  The raw Unix socket was ruled out because its format isn't documented.
- Settings `cli-path` and `socket-path` are passed as `OPENPETS_CLI` and
  `OPENPETS_SOCKET`.

To release a new version:

1. Bump the version in both `openpets-notify/extension.json` and `VERSION` in
   `server.py`.
2. Run the tests.
3. Copy the folder into the drafts folder, validate it, and submit it as a draft.

### OpenPets CLI reference

These were checked against a real install:

- `openpets notify --title T --status S [--text X] [--thread UUID] [--url U --button B] [--ttl S]`
  prints the thread UUID. `--url` also takes app links (`opencode://`) and
  `file:///Applications/X.app`, which brings that app to the front. The plugin
  accepts those, but no other `file://` links. Without `--thread` it makes a new one. It accepts any
  `--status` value, so the plugin checks the status itself.
- `openpets clear --thread UUID`
- `openpets animate NAME [--loop|--once] [--ttl S]`, `openpets stop-animation`
- `openpets ping` prints `pong`.
- There is no "clear all" command.

### Publishing

A PR to [Lee-xeo/cage-plugins](https://github.com/Lee-xeo/cage-plugins) is
optional, since the plugin is macOS only. A PR would need:

- `i18n.json` with the description (and display name) in all 15 UI languages;
- a `plugin.json` manifest (`kind: "host"`, `platforms: ["darwin"]`) instead
  of `extension.json`;
- a check of whether macOS-only host plugins go in `plugins/` or
  `targets/darwin-*/`.

## License

MIT. See [LICENSE](LICENSE).
