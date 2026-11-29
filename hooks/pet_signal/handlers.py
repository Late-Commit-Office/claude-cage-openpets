"""What each hook event does. Each handler gets the hook payload and the session's
state dict; the caller saves the state afterwards.

  UserPromptSubmit   clear any bubble, loop 'review' (thinking)
  PreToolUse         first tool of the turn: loop 'running'
                     AskUserQuestion: urgent wait (see below)
  PermissionRequest  terminal approval dialog: urgent wait
  PostToolUse        after AskUserQuestion, or the last approved tool: clear the bubble, back to 'running'
                     otherwise re-send 'running' if it is stale (the pet may have been dragged)
  PostToolUseFailure the same, and remember that the last tool failed
  PostToolBatch      all tool calls of a batch are done: clear what is left of a permission
                     bubble (a denied tool gets no PostToolUse)
  Stop               question at the end of the reply: 'waiting' for a few seconds, plus a bubble
                     tools used and the last one failed: 'failed' plus a bubble
                     tools used: jump for a few seconds, plus a 'done' bubble if it took >= 30 s
                     no tools: back to idle
  Notification       idle_prompt (~60 s after Claude stopped) while Stop never ran, i.e. the
                     user interrupted with Esc: clear the bubble and stop the animation

Urgent waits block Claude until the user answers: a permission prompt or
AskUserQuestion. They wave, loop 'waiting' and show a bubble, and while one is
open, other sessions leave the animation alone (store.others_urgent). A question
at the end of a reply isn't urgent: the work is done, so it plays briefly and
doesn't hold the pet.
"""
import hashlib
import json
import time

from . import pet, store
from .bubbles import bubble, clean, clear_bubble, describe_tool
from .reply import closing_question, last_reply

QUESTION_TTL = 600     # bubble and 'waiting' loop for an urgent wait
DONE_TTL = 1800        # 'done' / 'failed' / closing question bubble, in case the user is away
DONE_BUBBLE_MIN = 30   # seconds of work before a 'done' bubble is worth showing
BRIEF = 4              # seconds of 'jumping', 'failed' or 'waiting' at the end of a turn


# ---------- the pet, shared with other sessions ----------

def yield_pet(payload, state):
    """True if this session should leave the pet alone: another session is in an
    urgent wait and this one isn't."""
    return not state.get("urgent_at") and store.others_urgent(store.state_path(payload))


def loop(payload, state, name):
    state.pop("seq", None)  # cancel a pending delayed step even if the loop is skipped
    if not yield_pet(payload, state):
        pet.loop(state, name)


def play(payload, state, name):
    """A short animation at the end of a turn."""
    if not yield_pet(payload, state):
        pet.animate(name, "loop", BRIEF)


def stop(payload, state):
    if not yield_pet(payload, state):
        pet.stop_animation()


# ---------- waits ----------

def urgent_wait(payload, state, title, text):
    """Claude is blocked until the user answers. Marks the session as urgent first,
    so other sessions see it while this run is still talking to the pet."""
    state.setdefault("urgent_at", time.time())
    store.save(payload, state)
    bubble(payload, state, title, "waiting", text, QUESTION_TTL)
    pet.animate("waving", "loop", 3)
    pet.later(payload, state, (3, "waiting", "loop", QUESTION_TTL))


def tool_key(payload):
    """Identifies a tool call across events. PermissionRequest has no tool_use_id,
    so it's a hash of the tool name and input."""
    raw = json.dumps([payload.get("tool_name"), payload.get("tool_input")], sort_keys=True)
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def prompts_answered(payload, state):
    """Every prompt is answered: clear the bubble, back to 'running'."""
    state.pop("pending", None)
    state.pop("urgent_at", None)
    clear_bubble(state)
    state["phase"] = "running"
    loop(payload, state, "running")


def go_idle(state):
    """End the turn's prompts: none pending, not urgent, no delayed 'waiting', no bubble."""
    state["phase"] = "idle"
    for key in ("pending", "urgent_at", "seq"):
        state.pop(key, None)
    clear_bubble(state)


# ---------- events ----------

def on_prompt(payload, state):
    clear_bubble(state)
    state.pop("pending", None)
    state.pop("urgent_at", None)
    state.update(phase="review", started=time.time(), tools=0, last_failed=False)
    loop(payload, state, "review")


def on_pre_tool(payload, state):
    if payload.get("tool_name") == "AskUserQuestion":
        qs = (payload.get("tool_input") or {}).get("questions") or [{}]
        q = qs[0] if isinstance(qs[0], dict) else {}
        state["phase"] = "asking"
        urgent_wait(payload, state, f"Need your input: {clean(q.get('header') or 'decision', 40)}",
                    clean(q.get("question"), 160))
        return
    state["tools"] = state.get("tools", 0) + 1
    if state.get("pending"):
        return  # a parallel tool; a permission prompt is still open, keep 'waiting'
    if state.get("phase") != "running" or pet.stale(state):
        state["phase"] = "running"
        loop(payload, state, "running")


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
    urgent_wait(payload, state, "Needs your OK", text)


def on_post_tool(payload, state, failed=False):
    """Only the tool a prompt was for ends that prompt. With parallel tool calls,
    another tool can finish while the prompt is still open."""
    if payload.get("tool_name") == "AskUserQuestion":
        if not state.get("pending"):
            prompts_answered(payload, state)
        return
    state["last_failed"] = failed
    pending = state.get("pending")
    if pending:
        key = tool_key(payload)
        if key in pending:
            pending.remove(key)
            if not pending:
                prompts_answered(payload, state)
        return
    if state.get("phase") == "running" and pet.stale(state):
        loop(payload, state, "running")


def on_post_tool_failure(payload, state):
    on_post_tool(payload, state, failed=True)


def on_batch(payload, state):
    """All tool calls of a batch are done, so their prompts were answered, also the
    denied ones, which get no PostToolUse."""
    if state.get("pending") or state.get("phase") == "permission":
        prompts_answered(payload, state)


def on_stop(payload, state):
    if payload.get("stop_hook_active"):
        return
    question = closing_question(last_reply(payload))
    elapsed = time.time() - state.get("started", time.time())
    tools = state.get("tools", 0)
    go_idle(state)  # e.g. a permission bubble left over after a denial
    if question:
        # The work is done and the user may take a while: a bubble, and only a brief 'waiting'.
        bubble(payload, state, "Waiting for you", "waiting", clean(question, 160), DONE_TTL)
        play(payload, state, "waiting")
    elif tools and state.get("last_failed"):
        bubble(payload, state, "Something went wrong", "failed", "The last step failed. Take a look.",
               DONE_TTL)
        play(payload, state, "failed")
    elif tools:
        if elapsed >= DONE_BUBBLE_MIN:
            minutes = int(elapsed // 60)
            took = f"Finished after {minutes} min" if minutes else f"Finished after {int(elapsed)} s"
            bubble(payload, state, "Done", "done", took, DONE_TTL)
        play(payload, state, "jumping")
    else:
        stop(payload, state)


def on_notification(payload, state):
    """Claude Code doesn't run Stop when the user interrupts with Esc. idle_prompt
    comes about 60 s after Claude stopped responding; if Stop didn't run for that,
    the turn was interrupted, so tidy up what it left. After a normal Stop the phase
    is 'idle' and a closing question's bubble stays."""
    if payload.get("notification_type") != "idle_prompt":
        return
    if state.get("phase") in (None, "idle"):
        return
    go_idle(state)
    stop(payload, state)


HANDLERS = {
    "UserPromptSubmit": on_prompt,
    "PreToolUse": on_pre_tool,
    "PermissionRequest": on_permission,
    "PostToolUse": on_post_tool,
    "PostToolUseFailure": on_post_tool_failure,
    "PostToolBatch": on_batch,
    "Stop": on_stop,
    "Notification": on_notification,
}
