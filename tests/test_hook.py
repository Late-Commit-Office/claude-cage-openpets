"""Unit tests for hooks/pet-signal.py (pure functions only; no pet, no network).

Run from the repo root:  python3 -m unittest discover -s tests -v
"""
import importlib.util
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "hooks" / "pet-signal.py"
spec = importlib.util.spec_from_file_location("pet_signal", HOOK)
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)


class ClosingQuestionTests(unittest.TestCase):
    def q(self, text):
        return hook.closing_question(text)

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
        q = hook.closing_question("Should I add the setup section to `README.md`?")
        self.assertEqual(hook.clean(q, 160), "Should I add the setup section to README.md?")

    def test_truncates_with_ellipsis(self):
        self.assertEqual(hook.clean("abcdefghij", 5), "abcd…")


if __name__ == "__main__":
    unittest.main()


class BubbleArgsTests(unittest.TestCase):
    def test_bubble_has_app_button(self):
        args = hook.bubble_args({"thread": "T"}, "Done", "done", "", 60)
        self.assertEqual(args["url"], hook.APP_URL)
        self.assertEqual(args["button_label"], hook.APP_BUTTON)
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
        original = hook.call
        hook.call = fake_call
        try:
            hook.bubble(state, "Done", "done", "x", 60)
        finally:
            hook.call = original
        self.assertEqual(len(sent), 2)
        self.assertNotIn("url", sent[1])
        self.assertEqual(state["thread"], "NEW")
