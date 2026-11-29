"""Tests for the pet hook (hooks/pet-signal.py and hooks/pet_signal/). No pet, no
network: calls to the pet go to a fake and state goes to a temporary folder.

Run from the repo root:  python3 -m unittest discover -s tests -v
"""
import importlib.util
import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HOOK = Path(__file__).resolve().parent.parent / "hooks" / "pet-signal.py"
spec = importlib.util.spec_from_file_location("pet_signal_entry", HOOK)
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)  # also puts hooks/ on sys.path

from pet_signal import bubbles, pet, reply, store  # noqa: E402


class ClosingQuestionTests(unittest.TestCase):
    def q(self, text):
        return reply.closing_question(text)

    def test_file_name_before_question_mark(self):
        self.assertEqual(self.q("Should I add the setup section to `README.md`?"),
                         "Should I add the setup section to `README.md`?")

    def test_file_names_mid_sentence(self):
        self.assertEqual(self.q("Do you want me to update `AGENTS.md` and `docs/plan.md` too?"),
                         "Do you want me to update `AGENTS.md` and `docs/plan.md` too?")

    def test_previous_sentence_is_dropped(self):
        self.assertEqual(self.q("I fixed `server.py`. Should I submit v0.1.2 as a draft?"),
                         "Should I submit v0.1.2 as a draft?")

    def test_question_followed_by_statement(self):
        self.assertEqual(self.q("Should I do it? If so, I'll start now."), "Should I do it?")

    def test_last_of_several_questions(self):
        self.assertEqual(self.q("Is it A? Or is it B?"), "Or is it B?")

    def test_closing_markdown_or_quotes(self):
        self.assertEqual(self.q("**Should I install it?**"), "**Should I install it?**")
        self.assertEqual(self.q('He asked "ready?"'), 'He asked "ready?"')

    def test_url_query_is_not_a_question(self):
        self.assertIsNone(self.q("Details are at https://example.com/x?y=1."))
        self.assertEqual(self.q("See https://example.com/x?y=1. Should I go on?"), "Should I go on?")

    def test_only_last_paragraph_counts(self):
        self.assertIsNone(self.q("Should I do it?\n\nDone, it's installed."))

    def test_question_on_its_own_line_in_last_paragraph(self):
        self.assertEqual(self.q("Two options:\n- A\n- B\nWhich one do you want?"),
                         "Which one do you want?")

    def test_no_question(self):
        self.assertIsNone(self.q("All done."))
        self.assertIsNone(self.q(""))
        self.assertIsNone(self.q(None))


class CleanTests(unittest.TestCase):
    def test_bubble_text_keeps_file_name(self):
        q = reply.closing_question("Should I add the setup section to `README.md`?")
        self.assertEqual(bubbles.clean(q, 160), "Should I add the setup section to README.md?")

    def test_truncates_with_ellipsis(self):
        self.assertEqual(bubbles.clean("abcdefghij", 5), "abcd…")


class BubbleArgsTests(unittest.TestCase):
    def test_bubble_has_app_button(self):
        args = bubbles.bubble_args({"thread": "T"}, "Done", "done", "", 60)
        self.assertEqual(args["url"], bubbles.APP_URL)
        self.assertEqual(args["button_label"], bubbles.APP_BUTTON)
        self.assertEqual(args["thread_id"], "T")
        self.assertNotIn("text", args)

    def test_falls_back_without_button_on_old_plugin(self):
        sent = []

        def fake_call(tool, args):
            sent.append(dict(args))
            if "url" in args:
                return {"isError": True}
            return {"structuredContent": {"thread_id": "NEW"}}

        state = {}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(store, "STATE_DIR", tmp), \
                mock.patch.object(pet, "call", fake_call):
            bubbles.bubble({"session_id": "s1"}, state, "Done", "done", "x", 60)
        self.assertEqual(len(sent), 2)
        self.assertNotIn("url", sent[1])
        self.assertEqual(state["thread"], "NEW")


class OverlappingHooksTests(unittest.TestCase):
    """The user answers a permission prompt while the PermissionRequest hook is still
    talking to the pet. The PostToolUse hook must wait for it, then clear the bubble."""

    def run_hook(self, payload):
        with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))):
            hook.main()

    def test_quick_approval_clears_permission_bubble(self):
        sent = []
        notify_started = threading.Event()

        def fake_call(tool, args):
            sent.append(tool)
            if tool == "pet_notify":
                notify_started.set()
                time.sleep(0.3)  # slow pet: the user approves meanwhile
                return {"structuredContent": {"thread_id": "T1"}}
            return {}

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(store, "STATE_DIR", tmp), \
                mock.patch.object(pet, "call", fake_call), \
                mock.patch.object(pet.subprocess, "Popen"):
            base = {"session_id": "s1", "tool_name": "Bash", "tool_input": {"command": "ls"}}
            self.run_hook({**base, "hook_event_name": "PreToolUse"})
            prompt = threading.Thread(target=self.run_hook,
                                      args=({**base, "hook_event_name": "PermissionRequest"},))
            prompt.start()
            notify_started.wait(2)
            self.run_hook({**base, "hook_event_name": "PostToolUse"})
            prompt.join()
            state = store.load({"session_id": "s1"})

        self.assertEqual(state["phase"], "running")
        self.assertNotIn("thread", state)
        self.assertNotIn("seq", state)  # the delayed 'waiting' loop is cancelled
        self.assertIn("pet_clear", sent)
        self.assertLess(sent.index("pet_notify"), sent.index("pet_clear"))


class ProjectNameTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("PET_PROJECT_NAME", None)

    def make(self, *parts):
        path = os.path.join(self.tmp.name, *parts)
        os.makedirs(path)
        return path

    def test_repo_root_from_subfolder(self):
        self.make("my-app", ".git")
        sub = self.make("my-app", "src", "lib")
        self.assertEqual(bubbles.project_name({"cwd": sub}), "my-app")

    def test_worktree_git_file(self):
        root = self.make("wt")
        open(os.path.join(root, ".git"), "w").close()
        self.assertEqual(bubbles.project_name({"cwd": root}), "wt")

    def test_no_repo_uses_cwd(self):
        folder = self.make("notes")
        self.assertEqual(bubbles.project_name({"cwd": folder}), "notes")

    def test_override_and_off(self):
        os.environ["PET_PROJECT_NAME"] = "Website"
        self.assertEqual(bubbles.project_name({"cwd": self.tmp.name}), "Website")
        os.environ["PET_PROJECT_NAME"] = ""
        self.assertEqual(bubbles.project_name({"cwd": self.tmp.name}), "")

    def test_long_name_truncated(self):
        folder = self.make("x" * 50)
        self.assertEqual(len(bubbles.project_name({"cwd": folder})), bubbles.PROJECT_MAX)

    def test_title_prefixed(self):
        self.assertEqual(bubbles.bubble_args({}, "Done", "done", "", 60, "my-app")["title"],
                         "my-app · Done")
        self.assertEqual(bubbles.bubble_args({}, "Done", "done", "", 60)["title"], "Done")


class PetSim(unittest.TestCase):
    """Runs hook events in-process against a fake pet and a temporary state folder."""

    def setUp(self):
        self.sent = []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patch in (mock.patch.object(store, "STATE_DIR", tmp.name),
                      mock.patch.object(pet, "call", self.fake_call),
                      mock.patch.object(pet.subprocess, "Popen")):
            patch.start()
            self.addCleanup(patch.stop)

    def fake_call(self, tool, args):
        self.sent.append((tool, args))
        if tool == "pet_notify":
            return {"structuredContent": {"thread_id": "T1"}}
        return {}

    def event(self, name, tool=None, command=None, **extra):
        payload = {"session_id": "s1", "hook_event_name": name, **extra}
        if tool:
            payload["tool_name"] = tool
            payload.setdefault("tool_input", {"command": command} if command else {"file_path": "/x"})
        with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))):
            hook.main()

    def state(self, session="s1"):
        return store.load({"session_id": session})

    def tools(self):
        return [t for t, _ in self.sent]

    def animations(self):
        return [a["name"] for t, a in self.sent if t == "pet_animate"]


class ParallelToolTests(PetSim):
    def test_other_tool_finishing_keeps_prompt(self):
        self.event("UserPromptSubmit")
        self.event("PreToolUse", "Read")
        self.event("PreToolUse", "Bash", "rm -rf build")
        self.event("PermissionRequest", "Bash", "rm -rf build")
        self.sent.clear()
        self.event("PostToolUse", "Read")
        self.assertNotIn("pet_clear", self.tools())
        self.assertNotIn("running", self.animations())
        self.assertEqual(self.state()["phase"], "permission")
        self.event("PostToolUse", "Bash", "rm -rf build")
        self.assertIn("pet_clear", self.tools())
        self.assertEqual(self.state()["phase"], "running")
        self.assertNotIn("pending", self.state())

    def test_parallel_pre_tool_does_not_hide_waiting(self):
        self.event("PreToolUse", "Bash", "a")
        self.event("PermissionRequest", "Bash", "a")
        self.sent.clear()
        self.event("PreToolUse", "Bash", "b")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.state()["phase"], "permission")

    def test_two_prompts_need_two_answers(self):
        self.event("PermissionRequest", "Bash", "a")
        self.event("PermissionRequest", "Bash", "b")
        texts = [a.get("text") for t, a in self.sent if t == "pet_notify"]
        self.assertEqual(texts[-1], "Bash: b (+1 more)")
        self.sent.clear()
        self.event("PostToolUseFailure", "Bash", "a")
        self.assertNotIn("pet_clear", self.tools())
        self.event("PostToolUse", "Bash", "b")
        self.assertIn("pet_clear", self.tools())

    def test_denied_prompt_cleared_by_batch_end(self):
        self.event("PermissionRequest", "Bash", "a")
        self.sent.clear()
        self.event("PostToolBatch", tool_calls=[])
        self.assertIn("pet_clear", self.tools())
        self.assertEqual(self.state()["phase"], "running")

    def test_batch_without_prompt_does_nothing(self):
        self.event("PreToolUse", "Read")
        self.sent.clear()
        self.event("PostToolBatch", tool_calls=[])
        self.assertEqual(self.sent, [])


class InterruptTests(PetSim):
    def test_esc_on_permission_prompt_tidied_by_idle_prompt(self):
        self.event("UserPromptSubmit")
        self.event("PermissionRequest", "Bash", "a")
        self.sent.clear()
        self.event("Notification", notification_type="idle_prompt")
        self.assertIn("pet_clear", self.tools())
        self.assertIn("pet_stop_animation", self.tools())
        state = self.state()
        self.assertEqual(state["phase"], "idle")
        self.assertNotIn("pending", state)
        self.assertNotIn("seq", state)

    def test_esc_while_working_stops_running(self):
        self.event("UserPromptSubmit")
        self.event("PreToolUse", "Read")
        self.sent.clear()
        self.event("Notification", notification_type="idle_prompt")
        self.assertEqual(self.tools(), ["pet_stop_animation"])

    def test_after_normal_stop_question_bubble_stays(self):
        self.event("UserPromptSubmit")
        self.event("Stop", last_assistant_message="Should I commit it?")
        self.sent.clear()
        self.event("Notification", notification_type="idle_prompt")
        self.assertEqual(self.sent, [])

    def test_other_notifications_ignored(self):
        self.event("UserPromptSubmit")
        self.sent.clear()
        self.event("Notification", notification_type="permission_prompt")
        self.assertEqual(self.sent, [])

    def test_loops_have_ttl(self):
        self.event("UserPromptSubmit")
        self.event("PreToolUse", "Read")
        loops = [a for t, a in self.sent if t == "pet_animate" and a["name"] in ("review", "running")]
        self.assertEqual(len(loops), 2)
        self.assertTrue(all(a.get("ttl_seconds") == pet.LOOP_TTL for a in loops))


class SlowPetTests(PetSim):
    def test_bubble_thread_saved_before_the_rest_of_the_run(self):
        seen = {}
        fake = self.fake_call

        def call(tool, args):
            if tool == "pet_animate" and "thread" not in seen:
                seen["thread"] = store.load({"session_id": "s1"}).get("thread")
            return fake(tool, args)

        with mock.patch.object(pet, "call", call):
            self.event("PermissionRequest", "Bash", "a")
        self.assertEqual(seen["thread"], "T1")

    def test_run_survives_pet_timing_out(self):
        def call(tool, args):
            if tool == "pet_animate":
                raise TimeoutError("slow pet")
            return self.fake_call(tool, args)

        with mock.patch.object(pet, "call", call):
            with self.assertRaises(TimeoutError):
                self.event("PermissionRequest", "Bash", "a")
        state = self.state()
        self.assertEqual(state["thread"], "T1")
        self.assertEqual(len(state["pending"]), 1)


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.timeouts = []
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = b'{"result": {}}'

        def urlopen(req, timeout):
            self.timeouts.append(timeout)
            return resp

        for patch in (mock.patch.object(pet, "server", return_value={"url": "http://x"}),
                      mock.patch.object(pet.urllib.request, "urlopen", urlopen),
                      mock.patch.object(pet, "_deadline", None)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_call_timeout_without_budget(self):
        pet.call("pet_ping", {})
        self.assertEqual(self.timeouts, [pet.CALL_TIMEOUT])

    def test_budget_shortens_last_call(self):
        pet.start_budget(1)
        pet.call("pet_ping", {})
        self.assertLessEqual(self.timeouts[0], 1)

    def test_spent_budget_skips_the_call(self):
        pet.start_budget(0)
        with self.assertRaises(TimeoutError):
            pet.call("pet_ping", {})
        self.assertEqual(self.timeouts, [])

    def test_lock_wait_fits_hook_timeout(self):
        snippet = json.loads((HOOK.parent / "settings-snippet.json").read_text())
        timeout = min(h["timeout"] for entries in snippet["hooks"].values()
                      for e in entries for h in e["hooks"])
        self.assertGreater(store.LOCK_WAIT, pet.RUN_BUDGET + 0.5)  # outlasts another run
        self.assertLessEqual(store.LOCK_WAIT + pet.RUN_BUDGET + 2, timeout)  # + startup


class SharedPetTests(PetSim):
    """One pet, several sessions: an urgent wait in one holds the animation."""

    def test_permission_prompt_holds_pet_against_other_session(self):
        self.event("PermissionRequest", "Bash", "a", session_id="A")
        self.sent.clear()
        self.event("UserPromptSubmit", session_id="B")
        self.event("PreToolUse", "Read", session_id="B")
        self.event("Stop", session_id="B", last_assistant_message="Done.")
        self.assertEqual(self.animations(), [])
        self.assertNotIn("pet_stop_animation", self.tools())
        self.assertEqual(self.state("B")["phase"], "idle")

    def test_other_session_bubbles_still_shown(self):
        self.event("PermissionRequest", "Bash", "a", session_id="A")
        self.event("UserPromptSubmit", session_id="B")
        self.sent.clear()
        self.event("PermissionRequest", "Bash", "b", session_id="B")
        self.assertEqual(self.tools().count("pet_notify"), 1)
        self.assertIn("waving", self.animations())  # urgent too: it may animate

    def test_ask_user_question_is_urgent(self):
        self.event("PreToolUse", "AskUserQuestion", session_id="A",
                   tool_input={"questions": [{"header": "Pick", "question": "A or B?"}]})
        self.assertIn("urgent_at", self.state("A"))
        titles = [a["title"] for t, a in self.sent if t == "pet_notify"]
        self.assertTrue(titles[-1].endswith("Need your input: Pick"))
        self.sent.clear()
        self.event("UserPromptSubmit", session_id="B")
        self.assertEqual(self.animations(), [])

    def test_pet_free_again_after_answer(self):
        self.event("PermissionRequest", "Bash", "a", session_id="A")
        self.event("PostToolUse", "Bash", "a", session_id="A")
        self.assertNotIn("urgent_at", self.state("A"))
        self.sent.clear()
        self.event("UserPromptSubmit", session_id="B")
        self.assertEqual(self.animations(), ["review"])

    def test_old_urgent_wait_ignored(self):
        self.event("PermissionRequest", "Bash", "a", session_id="A")
        state = self.state("A")
        state["urgent_at"] -= store.URGENT_MAX + 1
        store.save({"session_id": "A"}, state)
        self.sent.clear()
        self.event("UserPromptSubmit", session_id="B")
        self.assertEqual(self.animations(), ["review"])

    def test_urgent_marked_before_talking_to_pet(self):
        seen = {}
        fake = self.fake_call

        def call(tool, args):
            seen.setdefault(tool, store.load({"session_id": "A"}).get("urgent_at"))
            return fake(tool, args)

        with mock.patch.object(pet, "call", call):
            self.event("PermissionRequest", "Bash", "a", session_id="A")
        self.assertIsNotNone(seen["pet_notify"])


class ClosingQuestionAnimationTests(PetSim):
    def test_brief_waiting_no_loop_no_delayed_step(self):
        self.event("UserPromptSubmit")
        self.sent.clear()
        with mock.patch.object(pet, "later") as later:
            self.event("Stop", last_assistant_message="Should I commit it?")
        later.assert_not_called()
        anims = [a for t, a in self.sent if t == "pet_animate"]
        self.assertEqual(anims, [{"name": "waiting", "mode": "loop", "ttl_seconds": 4}])
        self.assertNotIn("urgent_at", self.state())
        self.assertIn("pet_notify", self.tools())

    def test_does_not_hold_other_sessions(self):
        self.event("Stop", session_id="A", last_assistant_message="Should I commit it?")
        self.sent.clear()
        self.event("UserPromptSubmit", session_id="B")
        self.assertEqual(self.animations(), ["review"])


if __name__ == "__main__":
    unittest.main()
