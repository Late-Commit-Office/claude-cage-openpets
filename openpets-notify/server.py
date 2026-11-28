#!/usr/bin/env python3
"""MCP server that forwards notifications to the local OpenPets desktop pet via its CLI."""
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import uuid

VERSION = "0.1.2"

STATUSES = ["running", "review", "done", "failed", "waiting", "message"]
ANIMATIONS = [
    "idle", "running-right", "running-left", "waving", "jumping",
    "failed", "waiting", "running", "review",
]

TOOLS = [
    {
        "name": "pet_notify",
        "description": (
            "Show or update a status bubble on the user's OpenPets desktop pet. "
            "Use it to report progress on a longer task: call once with status 'running' "
            "(no thread_id), keep the returned thread_id, and pass it on later calls so the "
            "same bubble is updated instead of a new one appearing. Finish with 'done' or "
            "'failed', or 'review'/'waiting' when the user's input is needed."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short headline, e.g. the task name."},
                "status": {"type": "string", "enum": STATUSES, "description": "Kind of update."},
                "text": {"type": "string", "description": "Optional one-line detail."},
                "thread_id": {
                    "type": "string",
                    "description": "thread_id returned by an earlier pet_notify call, to update that bubble.",
                },
                "url": {
                    "type": "string",
                    "description": (
                        "Optional link opened from the bubble's button: a web link, an app link "
                        "(e.g. opencode://), or file:///Applications/Name.app to bring that app "
                        "to the front."
                    ),
                },
                "button_label": {"type": "string", "description": "Optional label for the link button."},
                "ttl_seconds": {
                    "type": "integer", "minimum": 1, "maximum": 86400,
                    "description": "Optional time after which the bubble disappears.",
                },
            },
            "required": ["title", "status"],
        },
    },
    {
        "name": "pet_clear",
        "description": "Remove a status bubble previously shown with pet_notify. Only clear bubbles you created.",
        "inputSchema": {
            "type": "object",
            "properties": {"thread_id": {"type": "string", "description": "thread_id from pet_notify."}},
            "required": ["thread_id"],
        },
    },
    {
        "name": "pet_animate",
        "description": "Play an animation on the user's OpenPets desktop pet, e.g. 'jumping' to celebrate.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "enum": ANIMATIONS},
                "mode": {"type": "string", "enum": ["once", "loop"], "description": "Default: once."},
                "ttl_seconds": {"type": "integer", "minimum": 1, "maximum": 3600},
            },
            "required": ["name"],
        },
    },
    {
        "name": "pet_stop_animation",
        "description": "Stop an animation started with pet_animate and return the pet to its normal state.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "pet_ping",
        "description": "Check whether the OpenPets desktop pet is running and reachable.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

CLI_CANDIDATES = [
    os.path.expanduser("~/.local/bin/openpets"),
    "/Applications/OpenPets.app/Contents/MacOS/openpets-cli",
    os.path.expanduser("~/Applications/OpenPets.app/Contents/MacOS/openpets-cli"),
]


class ToolError(Exception):
    pass


def find_cli():
    configured = os.environ.get("OPENPETS_CLI", "").strip()
    if configured:
        path = os.path.expanduser(configured)
        if os.access(path, os.X_OK):
            return path
        raise ToolError(f"Configured OpenPets CLI path is not executable: {path}")
    for path in CLI_CANDIDATES:
        if os.access(path, os.X_OK):
            return path
    found = shutil.which("openpets")
    if found:
        return found
    raise ToolError(
        "OpenPets CLI not found. Install OpenPets (https://github.com/alterhq/openpets) "
        "or set the 'OpenPets CLI path' setting."
    )


def run_cli(args):
    cmd = [find_cli()] + args
    socket = os.environ.get("OPENPETS_SOCKET", "").strip()
    if socket:
        cmd += ["--socket", os.path.expanduser(socket)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    except subprocess.TimeoutExpired:
        raise ToolError("OpenPets did not respond within 15 seconds.")
    out = (proc.stdout or "").strip()
    if proc.returncode != 0:
        err = (proc.stderr or out or "").strip() or f"exit code {proc.returncode}"
        raise ToolError(f"OpenPets command failed: {err}. Is the OpenPets app running?")
    return out


def text(s, structured=None):
    result = {"content": [{"type": "text", "text": s}]}
    if structured is not None:
        result["structuredContent"] = structured
    return result


def req_str(args, key, max_len=500):
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"'{key}' is required.")
    return value.strip()[:max_len]


def valid_uuid(value):
    try:
        return str(uuid.UUID(value)).upper()
    except (ValueError, AttributeError, TypeError):
        raise ToolError("thread_id must be a UUID returned by pet_notify.")


URL_HELP = ("url must be an http(s):// link, an app link such as opencode://, "
            "or file:///Applications/Name.app to bring that app to the front")


def valid_url(url):
    """Web links, app URL schemes (myapp://...), or a file:// link to an .app bundle.
    Other file:// links and scheme-less values like javascript: are refused."""
    m = re.match(r"([A-Za-z][A-Za-z0-9+.-]*)://", url)
    if not m or any(c.isspace() for c in url):
        raise ToolError(URL_HELP)
    scheme = m.group(1).lower()
    if scheme == "file":
        path = urllib.parse.unquote(urllib.parse.urlparse(url).path).rstrip("/")
        if not path.endswith(".app") or "/../" in path + "/":
            raise ToolError(URL_HELP)
    return url


def tool_notify(args):
    title = req_str(args, "title", 200)
    status = req_str(args, "status")
    if status not in STATUSES:
        raise ToolError(f"status must be one of: {', '.join(STATUSES)}")
    thread = args.get("thread_id")
    thread = valid_uuid(thread) if thread else str(uuid.uuid4()).upper()
    cli = ["notify", "--title", title, "--status", status, "--thread", thread]
    if isinstance(args.get("text"), str) and args["text"].strip():
        cli += ["--text", args["text"].strip()[:1000]]
    if isinstance(args.get("url"), str) and args["url"].strip():
        url = valid_url(args["url"].strip())
        cli += ["--url", url]
        if isinstance(args.get("button_label"), str) and args["button_label"].strip():
            cli += ["--button", args["button_label"].strip()[:40]]
    if args.get("ttl_seconds") is not None:
        cli += ["--ttl", str(int(args["ttl_seconds"]))]
    out = run_cli(cli)
    thread = (out.splitlines()[-1].strip() if out else "") or thread
    return text(f"Shown on pet. thread_id: {thread}", {"thread_id": thread, "status": status})


def tool_clear(args):
    thread = valid_uuid(req_str(args, "thread_id"))
    run_cli(["clear", "--thread", thread])
    return text(f"Cleared bubble {thread}.")


def tool_animate(args):
    name = req_str(args, "name")
    if name not in ANIMATIONS:
        raise ToolError(f"name must be one of: {', '.join(ANIMATIONS)}")
    mode = args.get("mode") or "once"
    if mode not in ("once", "loop"):
        raise ToolError("mode must be 'once' or 'loop'")
    cli = ["animate", name, f"--{mode}"]
    if args.get("ttl_seconds") is not None:
        cli += ["--ttl", str(int(args["ttl_seconds"]))]
    run_cli(cli)
    return text(f"Playing '{name}' ({mode}).")


def tool_stop_animation(_args):
    run_cli(["stop-animation"])
    return text("Animation stopped.")


def tool_ping(_args):
    out = run_cli(["ping"])
    return text(f"OpenPets is running ({out or 'ok'}).")


HANDLERS = {
    "pet_notify": tool_notify,
    "pet_clear": tool_clear,
    "pet_animate": tool_animate,
    "pet_stop_animation": tool_stop_animation,
    "pet_ping": tool_ping,
}


def handle_call(name, arguments):
    handler = HANDLERS.get(name)
    if handler is None:
        return {"isError": True, "content": [{"type": "text", "text": f"unknown tool: {name}"}]}
    try:
        return handler(arguments if isinstance(arguments, dict) else {})
    except ToolError as exc:
        return {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
    except Exception as exc:  # keep the server alive on unexpected errors
        print(f"openpets-notify: {name} failed: {exc!r}", file=sys.stderr)
        return {"isError": True, "content": [{"type": "text", "text": f"Unexpected error: {exc}"}]}


def answer(message):
    method = message.get("method")
    params = message.get("params") or {}
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", "2024-11-05"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "openpets-notify", "version": VERSION},
        }
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        return handle_call(params.get("name", ""), params.get("arguments") or {})
    if method == "ping":
        return {}
    return None


def main():
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None,
                                         "error": {"code": -32700, "message": "parse error"}}) + "\n")
            sys.stdout.flush()
            continue
        if not isinstance(request, dict) or "id" not in request:
            continue
        result = answer(request)
        reply = {"jsonrpc": "2.0", "id": request["id"]}
        if result is None:
            reply["error"] = {"code": -32601, "message": "method not found"}
        else:
            reply["result"] = result
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
