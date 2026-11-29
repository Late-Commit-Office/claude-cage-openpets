"""Talking to the pet: the openpets-notify plugin's tools through the Cage 'computer'
MCP endpoint in ~/.claude.json, looping animations, and delayed steps."""
import json
import os
import subprocess
import sys
import time
import urllib.request

from . import store

CALL_TIMEOUT = 3     # max seconds for one call to the pet
RUN_BUDGET = 6       # max seconds one hook run spends on the pet (see store.LOCK_WAIT)
LOOP_TTL = 600       # 'review' / 'running' end by themselves if no event re-sends them (Esc)
REFRESH_EVERY = 10   # re-send the current loop after this many seconds (user may have dragged the pet)
ENTRY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "pet-signal.py")

_deadline = None  # set by start_budget(); None means no overall limit (delayed steps)


def start_budget(seconds=RUN_BUDGET):
    """Limit the time this run spends on the pet, so a slow or stuck pet can't push
    the hook past Claude Code's timeout, which would kill it before it saves."""
    global _deadline
    _deadline = time.monotonic() + seconds


def _timeout():
    timeout = CALL_TIMEOUT
    if _deadline is not None:
        timeout = min(timeout, _deadline - time.monotonic())
    if timeout < 0.2:
        raise TimeoutError("no time left for the pet in this hook run")
    return timeout


def server():
    """The computer MCP endpoint: {'url': ..., 'headers': {...}}."""
    with open(os.path.expanduser("~/.claude.json")) as f:
        return json.load(f)["mcpServers"]["computer"]


def call(tool, arguments):
    """Call a plugin tool. Raises when the pet is unreachable or slow, which ends
    the hook run; the state is still saved."""
    timeout = _timeout()
    endpoint = server()
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool, "arguments": arguments}}).encode()
    req = urllib.request.Request(endpoint["url"], data=body, method="POST", headers={
        **endpoint.get("headers", {}), "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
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


def stop_animation():
    call("pet_stop_animation", {})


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


# ---------- delayed steps ----------

def later(payload, state, *steps):
    """Run animation steps in a detached process so the hook returns at once.
    Each step is (delay_seconds, name, mode, ttl). The steps are skipped if the
    state's 'seq' token changes meanwhile (e.g. a permission prompt was answered)."""
    token = f"{time.time():.6f}"
    state["seq"] = token
    job = {"state": store.state_path(payload), "token": token, "steps": steps}
    subprocess.Popen([sys.executable, ENTRY, "--sequence", json.dumps(job)],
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
        with store.locked(job["state"]):
            if not still_current(job):
                return
            if name == "__stop__":
                stop_animation()
            else:
                animate(name, mode, ttl)
