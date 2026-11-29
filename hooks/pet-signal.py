#!/usr/bin/env python3
"""Claude Code hook: mirror what Claude is doing on the OpenPets desktop pet.

Claude Code runs this script for each registered event (hooks/settings-snippet.json);
the event name comes from the hook payload. What each event does is in
pet_signal/handlers.py. Bubbles appear only when the user's attention is needed.

It never fails the hook and prints nothing on stdout. Runs of one session take
turns through a lock file, so a quick approval can't overtake the prompt's own hook.
`pet-signal.py --sequence <job>` is the detached process for delayed animation steps.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pet_signal import pet, store  # noqa: E402
from pet_signal.handlers import HANDLERS  # noqa: E402


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--sequence":
        pet.run_sequence(json.loads(sys.argv[2]))
        return
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = {}
    event = payload.get("hook_event_name") or (sys.argv[1] if len(sys.argv) > 1 else "")
    handler = HANDLERS.get(event)
    if not handler:
        return
    with store.locked(store.state_path(payload)):
        pet.start_budget()
        state = store.load(payload)
        before = json.dumps(state, sort_keys=True)
        try:
            handler(payload, state)
        finally:
            if json.dumps(state, sort_keys=True) != before:
                store.save(payload, state)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # never break the session over a pet
        print(f"pet-signal: {exc}", file=sys.stderr)
    sys.exit(0)
