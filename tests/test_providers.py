"""Checks each kind of AI service against a pretend server on this computer. No real keys, no cost."""

import importlib.util
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from agentnet import agents, providers
from agentnet.llm import Busy, ModelError, Ollama, Replay
from agentnet.network import Stopped
from agentnet.providers import Claude, OpenAIStyle, Team, simple_schema
from agentnet.scenarios import SCENARIOS, World

SCHEMA = {"type": "object", "properties": {"working": {"type": "string", "pattern": "^1", "maxLength": 5}}, "required": ["working"]}
TEST_KEY = "test-key-not-real"


class PretendService(BaseHTTPRequestHandler):
    status, reply, seen = 200, {}, {}
    first = []      # statuses to give before the usual one

    def do_POST(self):
        cls = type(self)
        cls.seen = {"path": self.path, "headers": dict(self.headers),
                    "body": json.loads(self.rfile.read(int(self.headers["Content-Length"])))}
        self.answer(cls.first.pop(0) if cls.first else cls.status)

    def do_GET(self):
        self.answer(200 if self.headers.get("Authorization") == f"Bearer {TEST_KEY}" else 400)

    def answer(self, status):
        content = json.dumps(type(self).reply if status == 200 else {"error": "Incorrect API key" if status == 400 else "Limit reached for this API key"}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *args):
        pass


class Services(unittest.TestCase):
    def setUp(self):
        server = HTTPServer(("127.0.0.1", 0), PretendService)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"
        PretendService.status = 200
        env = mock.patch.dict(os.environ, {"OPENAI_API_KEY": TEST_KEY, "ANTHROPIC_API_KEY": TEST_KEY, "ANTHROPIC_BASE_URL": self.url})
        env.start()
        self.addCleanup(env.stop)

    def openai(self, message, finish="stop"):
        PretendService.reply = {"choices": [{"message": message, "finish_reason": finish}]}
        with mock.patch.dict(providers.PROVIDERS["openai"], {"url": self.url}):
            return OpenAIStyle("openai", "some-model").ask("hello", SCHEMA)

    def test_openai_style(self):
        self.assertEqual(self.openai({"content": '{"working": "1 + 1"}'}), {"working": "1 + 1"})
        self.assertEqual(PretendService.seen["path"], "/chat/completions")
        self.assertEqual(PretendService.seen["headers"]["Authorization"], f"Bearer {TEST_KEY}")
        self.assertTrue(PretendService.seen["body"]["response_format"]["json_schema"]["strict"])

    def test_openai_style_problems_are_plain_and_hide_the_key(self):
        for message, finish in (({"content": None, "refusal": "no"}, "stop"), ({"content": None}, "stop"), ({"content": "{"}, "stop"), ({"content": "{}"}, "length")):
            with self.assertRaises(ModelError):
                self.openai(message, finish)
        PretendService.status = 401
        with self.assertRaises(ModelError) as caught:
            self.openai({"content": "{}"})
        self.assertEqual(str(caught.exception), "OpenAI refused the key")

    def test_a_busy_service_is_tried_again(self):
        world, answer = World(Team({})), {"working": "1 + 1"}
        world.asha.llm = mock.Mock(ask=mock.Mock(side_effect=[Busy("busy"), Busy("busy"), answer]))
        with mock.patch.object(agents.time, "sleep") as sleep:
            self.assertEqual(world.asha.think("x", {}), answer)
        self.assertEqual(sleep.call_count, 2)
        for status in (503, 429):
            PretendService.first = [status]
            with self.assertRaises(Busy) as caught:
                self.openai({"content": "{}"})
            self.assertNotIn("key", str(caught.exception))

    def test_a_stop_also_ends_the_retries(self):
        world = World(Team({}))
        world.asha.llm = mock.Mock(ask=mock.Mock(side_effect=Busy("busy")))
        with mock.patch.object(agents.time, "sleep", lambda _: world.network.set_stopped(True)), self.assertRaises(Stopped):
            world.asha.think("x", {})
        self.assertEqual(world.asha.llm.ask.call_count, 1)

    def test_a_dropped_connection_is_a_plain_error(self):
        with mock.patch("agentnet.llm._post", side_effect=ConnectionAbortedError()), self.assertRaisesRegex(ModelError, "cannot reach Ollama"):
            Ollama().ask("x", {})

    def test_the_page_says_what_really_went_wrong(self):
        world = World(Replay(), seed=7)
        world.asha.llm = world.bilal.llm = mock.Mock(ask=mock.Mock(side_effect=ModelError("OpenAI refused the key")))
        self.assertIn("refused the key", SCENARIOS["teamwork"](world)["reason"])
        world = World(Replay(), seed=7)
        for checker in (world.checker, world.dina):
            world.network.set_stopped(True, checker.id)
        self.assertIn("may be stopped", SCENARIOS["teamwork"](world)["reason"])

    def test_a_model_without_schemas_is_asked_in_words(self):
        PretendService.first = [422]
        self.assertEqual(self.openai({"content": '```json\n{"working": "1 + 1"}\n```'}), {"working": "1 + 1"})
        self.assertNotIn("response_format", PretendService.seen["body"])
        PretendService.first = [422]
        with self.assertRaises(ModelError):
            self.openai({"content": '{"something": "else"}'})

    def test_a_typed_key_is_checked_and_kept_in_memory_only(self):
        PretendService.reply = {"data": [{"id": "models/new-model"}, {"id": "new-image-model"}]}
        with mock.patch.dict(providers.PROVIDERS["grok"], {"url": self.url, "models": []}), mock.patch.dict(os.environ, {"XAI_API_KEY": ""}):
            with self.assertRaisesRegex(ValueError, "refused the key"):
                providers.use_key("grok", "a-wrong-key")
            self.assertEqual(providers.missing("grok"), "Needs a key")
            providers.use_key("grok", TEST_KEY)
            self.addCleanup(providers.use_key, "grok", "")
            self.assertEqual(providers.models_for("grok"), ["new-model"])
            self.assertEqual(providers.missing("grok"), "")
            self.assertNotIn(TEST_KEY, json.dumps(Team({}).describe()))

    @unittest.skipUnless(importlib.util.find_spec("anthropic"), "the optional anthropic package is not installed")
    def test_claude(self):
        PretendService.reply = {"id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "stop_sequence": None,
                                "content": [{"type": "text", "text": '{"working": "1 + 1"}'}], "stop_reason": "end_turn",
                                "usage": {"input_tokens": 1, "output_tokens": 1}}
        self.assertEqual(Claude("claude-opus-5-6").ask("hello", SCHEMA), {"working": "1 + 1"})
        self.assertEqual(PretendService.seen["path"], "/v1/messages")
        self.assertEqual(PretendService.seen["body"]["output_config"]["format"]["type"], "json_schema")
        PretendService.reply = PretendService.reply | {"stop_reason": "refusal"}
        with self.assertRaises(ModelError):
            Claude("claude-opus-5-6").ask("hello", SCHEMA)
        PretendService.status = 401
        with self.assertRaises(ModelError) as caught:
            Claude("claude-opus-5-6").ask("hello", SCHEMA)
        self.assertEqual(str(caught.exception), "Claude refused the key")


class Choices(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "models.json"
        for patch in (mock.patch.object(providers, "CHOICES_FILE", self.file), mock.patch.object(providers, "local_models", lambda: ["small:1b"])):
            patch.start()
            self.addCleanup(patch.stop)

    def test_each_agent_can_have_its_own_model_and_shows_it(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": TEST_KEY}):
            team = Team()
            team.choose("Chen Checker", "openai", "some-model")
            team.choose("Asha Writer", "ollama", "small:1b")
            self.assertNotIn(TEST_KEY, self.file.read_text() + json.dumps(team.describe()))
        world = World(Team())       # a new Team reads the saved choices
        shown = {a.name: a.model for a in world.network.accounts.values()}
        self.assertEqual(shown["Chen Checker"], "some-model (OpenAI)")
        self.assertEqual(shown["Asha Writer"], "small:1b (this computer)")
        self.assertEqual(shown["Bilal Writer"], "qwen3:4b-instruct (this computer)")

    def test_a_model_that_cannot_work_is_refused(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            for choice in (("Chen Checker", "openai", "x"), ("Chen Checker", "ollama", "not-here"), ("Nobody", "ollama", "small:1b"),
                           ("Chen Checker", "other", "x"), ("Chen Checker", "ollama", "bad name!")):
                with self.assertRaises(ValueError, msg=choice):
                    Team().choose(*choice)
        self.assertFalse(self.file.exists())

    def test_a_damaged_choices_file_means_the_usual_models(self):
        for text in ("{", "[]", '{"Asha Writer": 5}', '{"Asha Writer": {"provider": "openai"}}'):
            self.file.write_text(text, encoding="utf-8")
            self.assertEqual(Team().choices["Asha Writer"], providers.DEFAULT, text)

    def test_limits_some_services_reject_are_removed(self):
        self.assertEqual(simple_schema(SCHEMA), {"type": "object", "properties": {"working": {"type": "string"}},
                                                 "required": ["working"], "additionalProperties": False})


if __name__ == "__main__":
    unittest.main()
