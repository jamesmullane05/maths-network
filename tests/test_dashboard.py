"""Runs the real web server and presses its buttons the way the page does."""

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from agentnet import dashboard
from agentnet.dashboard import Control, Server, make_handler
from agentnet.llm import Replay
from agentnet.scenarios import SCENARIOS, World


class Buttons(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        hold = mock.patch.object(dashboard, "HOLD", 0)
        hold.start()
        self.addCleanup(hold.stop)
        self.control = Control(Replay(), 7, runs=Path(folder.name))
        server = Server(("127.0.0.1", 0), None)
        server.RequestHandlerClass = make_handler(self.control, server.server_port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def get(self, path):
        with urllib.request.urlopen(self.url + path) as response:
            return response.read(), response.headers

    def post(self, path, body, headers=None):
        """Returns the status and the reply."""
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data=data, headers={"X-Agentnet": "1"} if headers is None else headers)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.load(error)

    def run_and_wait(self, scenario):
        status, reply = self.post("/run", {"scenario": scenario})
        self.assertEqual(status, 200, reply)
        for _ in range(500):
            state = json.loads(self.get("/state")[0])
            if not state["running"]:
                return state
            time.sleep(0.02)
        self.fail("the run never finished")

    def test_the_same_run_works_twice(self):
        for scenario in ("teamwork", "teamwork", "bad-work", "bad-work"):
            self.assertTrue(self.run_and_wait(scenario)["result"]["worksheet"], scenario)

    def test_a_stop_lasts_until_a_person_resumes(self):
        asha = self.control.world.asha.id
        self.post("/stop", {"stopped": True, "agent": asha})
        self.assertNotIn("Asha Writer", self.run_and_wait("teamwork")["result"].get("worksheet") or {"team": []})
        self.assertTrue(self.control.world.network.accounts[self.control.world.asha.id].stopped)
        self.post("/stop", {"stopped": True})
        status, reply = self.post("/run", {"scenario": "teamwork"})
        self.assertEqual((status, "Resume" in reply["error"]), (409, True))
        self.post("/stop", {"stopped": False})
        self.post("/stop", {"stopped": False, "agent": self.control.world.asha.id})
        self.assertIn("Asha Writer", self.run_and_wait("teamwork")["result"]["worksheet"]["team"])

    def test_a_stopped_attacker_stays_stopped_in_the_next_run(self):
        self.run_and_wait("bad-work")
        slacker = next(a for a in self.control.world.network.accounts.values() if a.name == "Slacker")
        self.post("/stop", {"stopped": True, "agent": slacker.id})
        self.run_and_wait("bad-work")
        entries = self.control.world.network.ledger.entries
        self.assertNotIn("Slacker", [e["actor"] for e in entries if e["action"] == "accept_job"])

    def test_a_run_cannot_slip_past_stop_everyone(self):
        stopping, carry_on = threading.Event(), threading.Event()

        def pause(entry):
            if entry["action"] == "stopped":
                stopping.set()
                carry_on.wait(5)
        self.control.world.network.ledger.listeners.append(pause)
        replies = []
        stop = threading.Thread(target=self.post, args=("/stop", {"stopped": True}))
        start = threading.Thread(target=lambda: replies.append(self.post("/run", {"scenario": "teamwork"})[0]))
        stop.start()
        stopping.wait(5)
        start.start()
        time.sleep(0.2)
        carry_on.set()
        stop.join()
        start.join()
        self.assertEqual(replies, [409])

    def test_a_stopped_attack_is_not_described_as_accepted(self):
        world = World(Replay(), seed=7)
        world.network.set_stopped(True)
        SCENARIOS["fake-reviews"](world)
        kinds = [e["data"]["kind"] for e in world.network.ledger.entries if e["action"] == "note"]
        self.assertIn("blocked", kinds)
        self.assertNotIn("no_effect", kinds)

    def test_a_bug_still_gives_the_page_an_answer(self):
        def broken(world):
            raise RuntimeError("bug")
        with mock.patch.dict(dashboard.SCENARIOS, {"fake-reviews": broken}), mock.patch.object(dashboard.traceback, "print_exc"):
            self.assertIn("unexpected", self.run_and_wait("fake-reviews")["result"]["stopped"])

    def test_bad_requests_are_refused(self):
        for path, body in (("/stop", {"stopped": "false"}), ("/change", b'{"questions": [1e999]}'), ("/run", b"[" * 5000), ("/run", b"x" * 20000),
                           ("/run", []), ("/stop", {"stopped": True, "agent": "nobody"})):
            self.assertEqual(self.post(path, body)[0], 400, (path, body[:20] if isinstance(body, bytes) else body))
        self.assertFalse(self.control.all_stopped)

    def test_other_websites_cannot_press_buttons(self):
        self.assertEqual(self.post("/stop", {"stopped": True}, headers={})[0], 403)
        self.assertEqual(self.get("/")[1]["X-Frame-Options"], "DENY")


if __name__ == "__main__":
    unittest.main()
