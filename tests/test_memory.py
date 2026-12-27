"""Checks that trust is kept between runs, belongs to a key rather than a name, and can be reset."""

import tempfile
import unittest
from unittest import mock
from pathlib import Path

from agentnet.dashboard import Control
from agentnet.identity import KeyPair
from agentnet.llm import Replay
from agentnet.memory import Memory
from agentnet.network import Refused
from agentnet.scenarios import World, bad_work, teamwork
from agentnet.trust import START, VOUCHED

SEED = 7        # the seed the replies were recorded with


class Remembering(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "memory.json"

    def world(self):
        return World(Replay(), seed=SEED, memory=Memory(self.file))

    def test_trust_and_identity_carry_over(self):
        first = self.world()
        self.assertTrue(teamwork(first)["success"])
        again = self.world()
        self.assertGreater(again.asha.trust, START)
        self.assertEqual([(a.id, a.trust) for a in again.honest], [(a.id, a.trust) for a in first.honest])
        self.assertEqual(again.planner.trust, VOUCHED)      # vouched for once, not every time

    def test_repeat_work_is_still_worth_less_after_a_restart(self):
        first = self.world()
        teamwork(first)
        gain = first.checker.trust - START
        again = self.world()
        teamwork(again)
        self.assertGreater(again.checker.trust, first.checker.trust)
        self.assertLess(again.checker.trust - first.checker.trust, gain)

    def test_a_penalty_is_saved_at_once(self):
        world = self.world()
        world.network._change_trust(world.asha.id, -15, "caught")
        self.assertEqual(self.world().asha.trust, START - 15)       # as if the program was closed right then

    def test_taking_the_name_does_not_take_the_trust(self):
        teamwork(self.world())
        imposter = World(Replay(), seed=SEED).asha
        self.assertNotEqual(imposter.id, self.world().asha.id)
        self.assertEqual(imposter.trust, START)

    def test_reset_starts_again_with_new_agents(self):
        control = Control(Replay(), SEED, Memory(self.file), self.file.parent)
        teamwork(control.world)
        old = control.world.asha.id
        control.reset_trust()
        self.assertEqual({a["name"]: a["trust"] for a in control.saved_trust()},
                         {"Priya Planner": VOUCHED, "Asha Writer": START, "Bilal Writer": START, "Chen Checker": START, "Dina Checker": START})
        self.assertNotEqual(self.world().asha.id, old)

    def test_attacks_do_not_touch_saved_trust(self):
        control = Control(Replay(), SEED, Memory(self.file), self.file.parent)
        teamwork(control.world)
        before = self.file.read_text(encoding="utf-8")
        control._new_world("bad-work")
        self.assertEqual(control.world.asha.trust, START)
        bad_work(control.world)
        self.assertEqual(self.file.read_text(encoding="utf-8"), before)
        self.assertGreater(control.saved_trust()[1]["trust"], START)

    def test_a_damaged_file_means_a_fresh_start(self):
        for text in ("", "{", "[]", '{"agents": {"Asha Writer": {"key": "zz", "trust": 100, "history": []}}, "passes": []}',
                     '{"agents": {"Asha Writer": {"key": "%s", "trust": NaN, "history": []}}, "passes": []}' % KeyPair().private_hex(),
                     '{"agents": {}, "passes": [["a", "b", Infinity]]}'):
            self.file.write_text(text, encoding="utf-8")
            self.assertEqual(self.world().asha.trust, START, text)

    def test_a_locked_file_does_not_spoil_the_worksheet(self):
        with mock.patch.object(Path, "replace", side_effect=PermissionError()), mock.patch("agentnet.memory.time.sleep"), \
                mock.patch("builtins.print") as said:
            self.assertTrue(teamwork(self.world())["success"])
        self.assertIn("Could not save trust", said.call_args[0][0])

    def test_replay_has_nothing_to_reset(self):
        with self.assertRaises(Refused):
            Control(Replay(), SEED).reset_trust()


if __name__ == "__main__":
    unittest.main()
