"""Per-session state file, and the lock that makes hook runs of a session take turns."""
import contextlib
import fcntl
import json
import os
import re
import time

STATE_DIR = os.path.expanduser("~/.claude/hooks/state")
# Max seconds to wait for another hook run of the same session. Longer than a run
# holds the lock (pet.RUN_BUDGET plus a little), so runs keep their order; and
# LOCK_WAIT + RUN_BUDGET + Python startup stays under the 15 s hook timeout.
LOCK_WAIT = 7
# An urgent wait older than this no longer holds the pet: the session was probably
# interrupted or closed. Same as the urgent bubble's TTL.
URGENT_MAX = 600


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


def others_urgent(own_path):
    """True if another session is in an urgent wait (a permission prompt or
    AskUserQuestion). Reads the other sessions' state files without their locks:
    saves replace a file in one step, so a read never sees half a file."""
    now = time.time()
    try:
        names = os.listdir(STATE_DIR)
    except OSError:
        return False
    for name in names:
        path = os.path.join(STATE_DIR, name)
        if not (name.startswith("pet-") and name.endswith(".json")) or path == own_path:
            continue
        try:
            with open(path) as f:
                since = json.load(f).get("urgent_at")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(since, (int, float)) and now - since < URGENT_MAX:
            return True
    return False


def save(payload, state):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = state_path(payload) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, state_path(payload))
