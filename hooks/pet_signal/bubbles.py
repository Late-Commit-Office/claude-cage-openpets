"""Bubbles: their text, the project name in the title, and the Open Cage button."""
import json
import os
import re

from . import pet, store

PROJECT_MAX = 30  # longest project name shown in a bubble title
# Every bubble gets a button that brings the app running Claude to the front (alterhq/openpets#1).
# The app has no URL scheme of its own, so it's a file:// link to the app bundle on the Mac.
# PET_APP_URL="" turns the button off.
APP_URL = os.environ.get("PET_APP_URL", "file:///Applications/Cage.app")
APP_BUTTON = os.environ.get("PET_APP_BUTTON", "Open Cage")


def clean(text, limit):
    text = re.sub(r"[*_`#>\[\]]", "", re.sub(r"\s+", " ", text or "")).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def project_name(payload):
    """Name of the project Claude works in, so bubbles from several sessions can be
    told apart: the folder holding .git above the session's cwd, else the cwd itself.
    PET_PROJECT_NAME overrides it; PET_PROJECT_NAME="" leaves titles unprefixed."""
    override = os.environ.get("PET_PROJECT_NAME")
    if override is not None:
        return clean(override, PROJECT_MAX)
    cwd = os.path.abspath(payload.get("cwd") or os.getcwd())
    path = cwd
    while not os.path.exists(os.path.join(path, ".git")):
        parent = os.path.dirname(path)
        if parent == path:  # no repo: use the cwd
            path = cwd
            break
        path = parent
    if path == os.path.expanduser("~"):
        return ""
    return clean(os.path.basename(path.rstrip("/")), PROJECT_MAX)


def describe_tool(payload):
    """One line saying what the tool wants to do, e.g. 'Bash: npm test'."""
    tool = payload.get("tool_name") or "a tool"
    inp = payload.get("tool_input") or {}
    detail = ""
    if isinstance(inp, dict):
        for key in ("command", "file_path", "notebook_path", "url", "pattern", "path"):
            if isinstance(inp.get(key), str) and inp[key].strip():
                detail = inp[key]
                if key.endswith("path"):
                    detail = os.path.basename(detail.rstrip("/")) or detail
                break
    return clean(f"{tool}: {detail}" if detail else tool, 160)


def bubble_args(state, title, status, text, ttl, project=""):
    if project:
        title = f"{project} · {title}"
    args = {"title": title, "status": status, "ttl_seconds": ttl}
    if text:
        args["text"] = text
    if APP_URL:
        args["url"] = APP_URL
        if APP_BUTTON:
            args["button_label"] = APP_BUTTON
    if state.get("thread"):
        args["thread_id"] = state["thread"]
    return args


def bubble(payload, state, title, status, text, ttl):
    """Show or update the session's bubble, titled with the project. Its thread is
    saved at once: if the run is killed later, the bubble can still be cleared."""
    args = bubble_args(state, title, status, text, ttl, project_name(payload))
    result = pet.call("pet_notify", args)
    if result.get("isError") and "url" in args:  # older plugin: only http(s) links allowed
        args.pop("url")
        args.pop("button_label", None)
        result = pet.call("pet_notify", args)
    thread = (result.get("structuredContent") or {}).get("thread_id")
    if not thread:
        m = re.search(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f-]{27}", json.dumps(result))
        thread = m.group(0) if m else None
    if thread:
        state["thread"] = thread
        store.save(payload, state)


def clear_bubble(state):
    thread = state.pop("thread", None)
    if thread:
        pet.call("pet_clear", {"thread_id": thread})
