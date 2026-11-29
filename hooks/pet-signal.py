#!/usr/bin/env python3
"""Claude Code hook: mirror what Claude is doing on the OpenPets desktop pet.

Registered for these events; the event name comes from the hook payload:
  UserPromptSubmit   clear any bubble, loop 'review' (thinking)
  PreToolUse         first tool of the turn: loop 'running'
                     AskUserQuestion: wave, loop 'waiting', show a bubble
  PermissionRequest  terminal approval dialog: wave, loop 'waiting', show a bubble
  PostToolUse        after AskUserQuestion, or the last approved tool: clear the bubble, back to 'running'
                     otherwise re-send 'running' if it is stale (the pet may have been dragged)
  PostToolUseFailure the same, and remember that the last tool failed
  PostToolBatch      all tool calls of a batch are done: clear what is left of a permission
                     bubble (a denied tool gets no PostToolUse)
  Stop               question at the end of the reply: wave, loop 'waiting', show a bubble
                     tools used and the last one failed: 'failed' plus a bubble
                     tools used: jump for a few seconds, plus a 'done' bubble if it took >= 30 s
                     no tools: back to idle
  Notification       idle_prompt (~60 s after Claude stopped) while Stop never ran, i.e. the
                     user interrupted with Esc: clear the bubble and stop the animation

Bubbles appear only when the user's attention is needed. It calls the openpets-notify
plugin's tools through the Cage 'computer' MCP endpoint in ~/.claude.json. It never
fails the hook and prints nothing on stdout. Runs of one session take turns
through a lock file, so a quick approval can't overtake the prompt's own hook.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

STATE_DIR = os.path.expanduser("~/.claude/hooks/state")
QUESTION_TTL = 600     # bubble for a pending question
LOOP_TTL = 600         # 'review' / 'running' end by themselves if no event re-sends them (Esc)
DONE_TTL = 1800        # 'done' / 'failed' bubble, in case the user is away
DONE_BUBBLE_MIN = 30   # seconds of work before a 'done' bubble is worth showing
REFRESH_EVERY = 10     # re-send the current loop after this many seconds (user may have dragged the pet)
PROJECT_MAX = 30       # longest project name shown in a bubble title
LOCK_WAIT = 10        # max seconds to wait for another hook run of the same session
# Every bubble gets a button that brings the app running Claude to the front (alterhq/openpets#1).
# The app has no URL scheme of its own, so it's a file:// link to the app bundle on the Mac.
# PET_APP_URL="" turns the button off.
APP_URL = os.environ.get("PET_APP_URL", "file:///Applications/Cage.app")
APP_BUTTON = os.environ.get("PET_APP_BUTTON", "Open Cage")


# ---------- OpenPets via the computer MCP endpoint ----------

def call(tool, arguments):
    with open(os.path.expanduser("~/.claude.json")) as f:
        server = json.load(f)["mcpServers"]["computer"]
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool, "arguments": arguments}}).encode()
    req = urllib.request.Request(server["url"], data=body, method="POST", headers={
        **server.get("headers", {}), "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        raw = resp.read().decode("utf-8", "replace")
    for line in raw.splitlines():  # SSE ("data: {...}") or plain JSON
        line = line[5:].strip() if line.startswith("data:") else line.strip()
        if line.startswith("{"):
            msg = json.loads(line)
            if "result" in msg:
                return msg["result"]
    return {}


def animate(name, mode="loop", ttl=None):
    args = {"name": name, "mode": mode}
    if ttl:
        args["ttl_seconds"] = ttl
    call("pet_animate", args)


def loop(state, name):
    """Start a looping animation and remember when, so it can be re-sent.
    Also cancels any pending delayed sequence (see later()). It has a TTL, so it
    doesn't run forever after an interrupt, which fires no hook."""
    animate(name, "loop", LOOP_TTL)
    state["animated_at"] = time.time()
    state.pop("seq", None)


def stale(state):
    """Dragging the pet replaces the loop and leaves it idle afterwards, and OpenPets
    doesn't report that, so re-send the loop once it's older than REFRESH_EVERY."""
    return time.time() - state.get("animated_at", 0) >= REFRESH_EVERY


def later(payload, state, *steps):
    """Run animation steps in a detached process so the hook returns at once.
    Each step is (delay_seconds, name, mode, ttl). The steps are skipped if the
    state's 'seq' token changes meanwhile (e.g. a permission prompt was answered)."""
    token = f"{time.time():.6f}"
    state["seq"] = token
    job = {"state": state_path(payload), "token": token, "steps": steps}
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "--sequence", json.dumps(job)],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def still_current(job):
    try:
        with open(job["state"]) as f:
            return json.load(f).get("seq") == job["token"]
    except (OSError, ValueError):
        return False


def run_sequence(job):
    for delay, name, mode, ttl in job["steps"]:
        if delay:
            time.sleep(delay)
        # Hold the lock so a hook can't change the pet between the check and the step.
        with locked(job["state"]):
            if not still_current(job):
                return
            if name == "__stop__":
                call("pet_stop_animation", {})
            else:
                animate(name, mode, ttl)


# ---------- per-session state ----------

def state_path(payload):
    sid = re.sub(r"[^A-Za-z0-9_-]", "", str(payload.get("session_id") or "default"))[:80]
    return os.path.join(STATE_DIR, f"pet-{sid}.json")


@contextlib.contextmanager
def locked(path):
    """Run one hook at a time per session. Hooks can overlap: the user may answer a
    permission prompt while the PermissionRequest hook is still talking to the pet,
    and the PostToolUse hook would then read the state from before the prompt and
    leave the 'Needs your OK' bubble up. Gives up waiting after LOCK_WAIT seconds."""
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(path + ".lock", "a") as f:
        deadline = time.time() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() >= deadline:
                    break  # run unlocked rather than block Claude
                time.sleep(0.05)
        try:
            yield
        finally:
            with contextlib.suppress(OSError):
                fcntl.flock(f, fcntl.LOCK_UN)


def load(payload):
    try:
        with open(state_path(payload)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(payload, state):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = state_path(payload) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, state_path(payload))


# ---------- bubbles ----------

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
    cwd = payload.get("cwd") or os.getcwd()
    path = os.path.abspath(cwd)
    while True:
        if os.path.exists(os.path.join(path, ".git")):
            break
        parent = os.path.dirname(path)
        if parent == path:  # no repo: use the cwd
            path = os.path.abspath(cwd)
            break
        path = parent
    name = os.path.basename(path.rstrip("/"))
    return clean(name, PROJECT_MAX) if path != os.path.expanduser("~") else ""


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


def bubble(state, title, status, text, ttl, project=""):
    args = bubble_args(state, title, status, text, ttl, project)
    result = call("pet_notify", args)
    if result.get("isError") and "url" in args:  # older plugin: only http(s) links allowed
        args.pop("url")
        args.pop("button_label", None)
        result = call("pet_notify", args)
    thread = (result.get("structuredContent") or {}).get("thread_id")
    if not thread:
        m = re.search(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f-]{27}", json.dumps(result))
        thread = m.group(0) if m else None
    if thread:
        state["thread"] = thread


def clear_bubble(state):
    thread = state.pop("thread", None)
    if thread:
        call("pet_clear", {"thread_id": thread})


def ask_for_attention(payload, state, title, text):
    bubble(state, title, "waiting", text, QUESTION_TTL, project_name(payload))
    animate("waving", "loop", 3)
    later(payload, state, (3, "waiting", "loop", QUESTION_TTL))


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


# ---------- reading Claude's last reply ----------

def last_reply(payload):
    text = payload.get("last_assistant_message")
    if isinstance(text, str) and text.strip():
        return text
    path = payload.get("transcript_path")
    if not path or not os.path.exists(path):
        return ""
    with open(path) as f:
        lines = f.readlines()[-200:]
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        msg = entry.get("message") or {}
        if entry.get("type") == "assistant" and msg.get("role") == "assistant":
            parts = [c.get("text", "") for c in msg.get("content", [])
                     if isinstance(c, dict) and c.get("type") == "text"]
            if any(p.strip() for p in parts):
                return "\n".join(parts)
    return ""


def closing_question(text):
    """The last question in the reply's last paragraph, or None.

    A sentence ends at '.', '!' or '?' only when whitespace follows it, so dots
    in file names (README.md) and '?' in URLs don't split or end sentences."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", (text or "").strip()) if p.strip()]
    if not paragraphs:
        return None
    sentences = re.split(r"(?<=[.!?])\s+|\n", paragraphs[-1])
    questions = [s.strip() for s in sentences if re.search(r"\?[\"')\]`*_]*$", s.strip())]
    return questions[-1] if questions else None


# ---------- event handlers ----------

def on_prompt(payload, state):
    clear_bubble(state)
    state.pop("pending", None)
    state.update(phase="review", started=time.time(), tools=0, last_failed=False)
    loop(state, "review")


def tool_key(payload):
    """Identifies a tool call across events. PermissionRequest has no tool_use_id,
    so it's a hash of the tool name and input."""
    raw = json.dumps([payload.get("tool_name"), payload.get("tool_input")], sort_keys=True)
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def prompts_answered(state):
    """Every permission prompt is answered: clear the bubble, back to 'running'."""
    state.pop("pending", None)
    clear_bubble(state)
    state["phase"] = "running"
    loop(state, "running")


def on_pre_tool(payload, state):
    tool = payload.get("tool_name", "")
    if tool == "AskUserQuestion":
        qs = (payload.get("tool_input") or {}).get("questions") or [{}]
        q = qs[0] if isinstance(qs[0], dict) else {}
        state["phase"] = "asking"
        ask_for_attention(payload, state, f"Need your input: {clean(q.get('header') or 'decision', 40)}",
                          clean(q.get("question"), 160))
        return
    state["tools"] = state.get("tools", 0) + 1
    if state.get("pending"):
        return  # a parallel tool; a permission prompt is still open, keep 'waiting'
    if state.get("phase") != "running" or stale(state):
        state["phase"] = "running"
        loop(state, "running")


def on_permission(payload, state):
    """The terminal is showing an approval dialog for a tool call. Print nothing,
    so the dialog is handled as usual."""
    if payload.get("tool_name") == "AskUserQuestion":
        return  # already handled in PreToolUse
    pending = state.setdefault("pending", [])
    pending.append(tool_key(payload))
    state["phase"] = "permission"
    text = describe_tool(payload)
    if len(pending) > 1:
        text += f" (+{len(pending) - 1} more)"
    ask_for_attention(payload, state, "Needs your OK", text)


def on_post_tool(payload, state, failed):
    """Only the tool a prompt was for ends that prompt. With parallel tool calls,
    another tool can finish while the prompt is still open."""
    if payload.get("tool_name") == "AskUserQuestion":
        if not state.get("pending"):
            prompts_answered(state)
        return
    state["last_failed"] = failed
    pending = state.get("pending")
    if pending:
        key = tool_key(payload)
        if key in pending:
            pending.remove(key)
            if not pending:
                prompts_answered(state)
        return
    if state.get("phase") == "running" and stale(state):
        loop(state, "running")


def on_batch(payload, state):
    """All tool calls of a batch are done, so their prompts were answered, also the
    denied ones, which get no PostToolUse."""
    if state.get("pending") or state.get("phase") == "permission":
        prompts_answered(state)


def on_stop(payload, state):
    if payload.get("stop_hook_active"):
        return
    question = closing_question(last_reply(payload))
    elapsed = time.time() - state.get("started", time.time())
    tools = state.get("tools", 0)
    state["phase"] = "idle"
    state.pop("pending", None)
    state.pop("seq", None)  # cancel a pending delayed 'waiting'
    if state.get("thread"):  # e.g. a permission bubble left over after a denial
        clear_bubble(state)
    if question:
        ask_for_attention(payload, state,"Waiting for you", clean(question, 160))
    elif tools and state.get("last_failed"):
        bubble(state, "Something went wrong", "failed", "The last step failed. Take a look.", DONE_TTL,
               project_name(payload))
        animate("failed", "loop", 4)
    elif tools:
        if elapsed >= DONE_BUBBLE_MIN:
            minutes = int(elapsed // 60)
            took = f"Finished after {minutes} min" if minutes else f"Finished after {int(elapsed)} s"
            bubble(state, "Done", "done", took, DONE_TTL, project_name(payload))
        animate("jumping", "loop", 4)
    else:
        call("pet_stop_animation", {})


def on_notification(payload, state):
    """Claude Code doesn't run Stop when the user interrupts with Esc. idle_prompt
    comes about 60 s after Claude stopped responding; if Stop didn't run for that,
    the turn was interrupted, so tidy up what it left. After a normal Stop the phase
    is 'idle' and a closing question's bubble stays."""
    if payload.get("notification_type") != "idle_prompt":
        return
    if state.get("phase") in (None, "idle"):
        return
    state["phase"] = "idle"
    state.pop("pending", None)
    state.pop("seq", None)  # cancel a pending delayed 'waiting'
    clear_bubble(state)
    call("pet_stop_animation", {})


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--sequence":
        run_sequence(json.loads(sys.argv[2]))
        return
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = {}
    event = payload.get("hook_event_name") or (sys.argv[1] if len(sys.argv) > 1 else "")
    with locked(state_path(payload)):
        state = load(payload)
        before = json.dumps(state, sort_keys=True)
        try:
            if event == "UserPromptSubmit":
                on_prompt(payload, state)
            elif event == "PreToolUse":
                on_pre_tool(payload, state)
            elif event == "PermissionRequest":
                on_permission(payload, state)
            elif event == "PostToolUse":
                on_post_tool(payload, state, failed=False)
            elif event == "PostToolUseFailure":
                on_post_tool(payload, state, failed=True)
            elif event == "PostToolBatch":
                on_batch(payload, state)
            elif event == "Notification":
                on_notification(payload, state)
            elif event == "Stop":
                on_stop(payload, state)
        finally:
            if json.dumps(state, sort_keys=True) != before:
                save(payload, state)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # never break the session over a pet
        print(f"pet-signal: {exc}", file=sys.stderr)
    sys.exit(0)
