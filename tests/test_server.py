"""Unit tests for openpets-notify/server.py.

They never touch the real pet: OPENPETS_CLI points at a fake CLI that logs its
arguments to a file and replies with canned output.

Run from the repo root:  python3 -m unittest discover -s tests -v
"""
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "openpets-notify" / "server.py"

spec = importlib.util.spec_from_file_location("openpets_server", SERVER)
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)

THREAD = "0F8C2A4E-1B3D-4E5F-8A9B-0C1D2E3F4A5B"

FAKE_CLI = """#!{python}
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
sys.stdout.write(os.environ.get("FAKE_STDOUT", ""))
sys.stderr.write(os.environ.get("FAKE_STDERR", ""))
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
"""


class FakeCliCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cli = Path(self.tmp.name) / "openpets"
        self.cli.write_text(FAKE_CLI.format(python=sys.executable))
        self.cli.chmod(self.cli.stat().st_mode | stat.S_IXUSR)
        self.log = Path(self.tmp.name) / "calls.log"
        self.env = {"OPENPETS_CLI": str(self.cli), "FAKE_LOG": str(self.log)}
        patcher = mock.patch.dict(os.environ, self.env)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("OPENPETS_SOCKET", None)

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(l) for l in self.log.read_text().splitlines()]

    def call(self, name, args=None):
        return server.handle_call(name, args or {})

    def assertError(self, result, fragment):
        self.assertTrue(result.get("isError"), result)
        self.assertIn(fragment, result["content"][0]["text"])


class NotifyTests(FakeCliCase):
    def test_new_bubble_generates_thread_and_uses_cli_output(self):
        os.environ["FAKE_STDOUT"] = THREAD + "\n"
        r = self.call("pet_notify", {"title": "Build", "status": "running"})
        self.assertFalse(r.get("isError"))
        self.assertEqual(r["structuredContent"], {"thread_id": THREAD, "status": "running"})
        (args,) = self.calls()
        self.assertEqual(args[:5], ["notify", "--title", "Build", "--status", "running"])
        self.assertEqual(args[5], "--thread")
        server.valid_uuid(args[6])  # a fresh UUID was sent

    def test_existing_thread_is_normalised_and_reused(self):
        r = self.call("pet_notify", {"title": "t", "status": "done", "thread_id": THREAD.lower()})
        (args,) = self.calls()
        self.assertEqual(args[args.index("--thread") + 1], THREAD)
        self.assertEqual(r["structuredContent"]["thread_id"], THREAD)  # falls back when CLI prints nothing

    def test_optional_flags(self):
        self.call("pet_notify", {
            "title": "t", "status": "review", "text": "  look  ",
            "url": "https://example.com", "button_label": "Open", "ttl_seconds": 60,
        })
        (args,) = self.calls()
        for flag, value in [("--text", "look"), ("--url", "https://example.com"),
                            ("--button", "Open"), ("--ttl", "60")]:
            self.assertEqual(args[args.index(flag) + 1], value)

    def test_app_links_accepted(self):
        for url in ["file:///Applications/Cage.app", "file:///Applications/My%20App.app/",
                    "opencode://", "vscode://file/x"]:
            with self.subTest(url=url):
                r = self.call("pet_notify", {"title": "t", "status": "done", "url": url})
                self.assertFalse(r.get("isError"))
                args = self.calls()[-1]
                self.assertEqual(args[args.index("--url") + 1], url)

    def test_button_ignored_without_url(self):
        self.call("pet_notify", {"title": "t", "status": "message", "button_label": "Open"})
        self.assertNotIn("--button", self.calls()[0])

    def test_long_title_truncated(self):
        self.call("pet_notify", {"title": "x" * 500, "status": "done"})
        args = self.calls()[0]
        self.assertEqual(len(args[args.index("--title") + 1]), 200)

    def test_validation_errors_do_not_call_cli(self):
        cases = [
            ({"status": "done"}, "'title' is required"),
            ({"title": "   ", "status": "done"}, "'title' is required"),
            ({"title": "t"}, "'status' is required"),
            ({"title": "t", "status": "bogus"}, "status must be one of"),
            ({"title": "t", "status": "done", "thread_id": "nope"}, "thread_id must be a UUID"),
            ({"title": "t", "status": "done", "url": "file:///etc/passwd"}, "url must be"),
            ({"title": "t", "status": "done", "url": "file:///Applications/../etc/x.app"}, "url must be"),
            ({"title": "t", "status": "done", "url": "javascript:alert(1)"}, "url must be"),
            ({"title": "t", "status": "done", "url": "example.com"}, "url must be"),
        ]
        for args, msg in cases:
            with self.subTest(args=args):
                self.assertError(self.call("pet_notify", args), msg)
        self.assertEqual(self.calls(), [])

    def test_every_status_accepted(self):
        for status in server.STATUSES:
            self.assertFalse(self.call("pet_notify", {"title": "t", "status": status}).get("isError"))


class ClearAnimatePingTests(FakeCliCase):
    def test_clear(self):
        r = self.call("pet_clear", {"thread_id": THREAD.lower()})
        self.assertFalse(r.get("isError"))
        self.assertEqual(self.calls(), [["clear", "--thread", THREAD]])

    def test_clear_requires_uuid(self):
        self.assertError(self.call("pet_clear", {}), "'thread_id' is required")
        self.assertError(self.call("pet_clear", {"thread_id": "abc"}), "thread_id must be a UUID")
        self.assertEqual(self.calls(), [])

    def test_animate_defaults_to_once(self):
        self.call("pet_animate", {"name": "jumping"})
        self.assertEqual(self.calls(), [["animate", "jumping", "--once"]])

    def test_animate_loop_with_ttl(self):
        self.call("pet_animate", {"name": "waiting", "mode": "loop", "ttl_seconds": 5})
        self.assertEqual(self.calls(), [["animate", "waiting", "--loop", "--ttl", "5"]])

    def test_every_animation_accepted(self):
        for name in server.ANIMATIONS:
            self.assertFalse(self.call("pet_animate", {"name": name}).get("isError"), name)

    def test_animate_validation(self):
        self.assertError(self.call("pet_animate", {"name": "dance"}), "name must be one of")
        self.assertError(self.call("pet_animate", {"name": "idle", "mode": "forever"}), "mode must be")
        self.assertEqual(self.calls(), [])

    def test_stop_animation(self):
        self.call("pet_stop_animation")
        self.assertEqual(self.calls(), [["stop-animation"]])

    def test_ping(self):
        os.environ["FAKE_STDOUT"] = "pong\n"
        r = self.call("pet_ping")
        self.assertIn("pong", r["content"][0]["text"])
        self.assertEqual(self.calls(), [["ping"]])

    def test_socket_setting_appended(self):
        os.environ["OPENPETS_SOCKET"] = "/tmp/pet.sock"
        self.call("pet_ping")
        self.assertEqual(self.calls(), [["ping", "--socket", "/tmp/pet.sock"]])


class CliFailureTests(FakeCliCase):
    def test_nonzero_exit_reports_stderr_and_hint(self):
        os.environ.update(FAKE_EXIT="1", FAKE_STDERR="connection refused")
        r = self.call("pet_ping")
        self.assertError(r, "connection refused")
        self.assertIn("Is the OpenPets app running?", r["content"][0]["text"])

    def test_timeout(self):
        with mock.patch.object(server.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("openpets", 15)):
            self.assertError(self.call("pet_ping"), "did not respond")

    def test_configured_cli_not_executable(self):
        os.environ["OPENPETS_CLI"] = str(Path(self.tmp.name) / "missing")
        self.assertError(self.call("pet_ping"), "not executable")

    def test_cli_not_found_anywhere(self):
        os.environ["OPENPETS_CLI"] = ""
        with mock.patch.object(server, "CLI_CANDIDATES", []), \
             mock.patch.object(server.shutil, "which", return_value=None):
            self.assertError(self.call("pet_ping"), "OpenPets CLI not found")

    def test_unknown_tool(self):
        self.assertError(self.call("pet_dance"), "unknown tool")

    def test_unexpected_exception_is_contained(self):
        with mock.patch.dict(server.HANDLERS, {"pet_ping": mock.Mock(side_effect=RuntimeError("boom"))}), \
             mock.patch("sys.stderr"):
            self.assertError(self.call("pet_ping"), "Unexpected error: boom")


class SchemaTests(unittest.TestCase):
    def test_tools_match_handlers(self):
        self.assertEqual({t["name"] for t in server.TOOLS}, set(server.HANDLERS))

    def test_no_stop_or_shutdown_tool(self):
        for t in server.TOOLS:
            self.assertNotRegex(t["name"], r"shutdown|quit|exit")

    def test_enums_match_constants(self):
        tools = {t["name"]: t for t in server.TOOLS}
        props = tools["pet_notify"]["inputSchema"]["properties"]
        self.assertEqual(props["status"]["enum"], server.STATUSES)
        self.assertEqual(tools["pet_animate"]["inputSchema"]["properties"]["name"]["enum"], server.ANIMATIONS)

    def test_descriptions_avoid_forbidden_words(self):
        for t in server.TOOLS:
            blob = json.dumps(t).lower()
            for word in ("cage", " vm", "guest"):
                self.assertNotIn(word, blob, t["name"])

    def test_version_matches_manifest(self):
        manifest = json.loads((ROOT / "openpets-notify" / "extension.json").read_text())
        self.assertEqual(manifest["version"], server.VERSION)


class StdioProtocolTests(unittest.TestCase):
    """Drive server.py as a subprocess, the way the host does."""

    def exchange(self, *lines):
        proc = subprocess.run([sys.executable, str(SERVER)], input="".join(lines),
                              capture_output=True, text=True, timeout=10,
                              env={**os.environ, "OPENPETS_CLI": "/nonexistent"})
        return [json.loads(l) for l in proc.stdout.splitlines()]

    def test_initialize_list_and_call(self):
        out = self.exchange(
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-03-26"}}) + "\n",
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n",
            "\n",
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}) + "\n",
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                        "params": {"name": "pet_ping", "arguments": {}}}) + "\n",
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "nope"}) + "\n",
            "{not json\n",
        )
        self.assertEqual([m["id"] for m in out], [1, 2, 3, 4, None])  # notification gets no reply
        self.assertEqual(out[0]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(out[0]["result"]["serverInfo"]["version"], server.VERSION)
        self.assertEqual(len(out[1]["result"]["tools"]), len(server.TOOLS))
        self.assertTrue(out[2]["result"]["isError"])  # CLI missing -> tool error, not a crash
        self.assertEqual(out[3]["error"]["code"], -32601)
        self.assertEqual(out[4]["error"]["code"], -32700)


if __name__ == "__main__":
    unittest.main()
