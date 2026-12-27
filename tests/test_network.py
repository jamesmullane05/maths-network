"""Fast tests using saved model replies. Run: python -m unittest"""

import dataclasses
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agentnet import network as network_module
from agentnet import trust
from agentnet.agents import TOPICS, Agent, Writer
from agentnet.dashboard import is_key_moment
from agentnet.identity import KeyPair, seal
from agentnet.ledger import Ledger, check_file
from agentnet.llm import Replay
from agentnet.maths import evaluate, for_people, inspect_questions, same_value
from agentnet.network import SOLVE, WRITE, Refused, Stopped
from agentnet.scenarios import SCENARIOS, World, change_questions
from agentnet.spotcheck import make_spot_check

SEED = 7
SPEC = {"topic": "fractions", "level": "x", "theme": "x", "count": 1}
GOOD = [{"question": "What is 1 + 1?", "working": "1 + 1", "answer": "2"}]


class Canned(Agent):
    """Hands in whatever result it was given."""

    result = GOOD

    def work(self, job):
        return self.result


def newcomer(world, name, permissions=("work", "hire", "review"), owner_keys=None, skill=WRITE):
    return Canned(world.network, name, f"{name} owner", owner_keys or KeyPair(), {skill: TOPICS}, list(permissions))


class Maths(unittest.TestCase):
    def test_exact(self):
        self.assertTrue(same_value("0.1 + 0.2", "3/10"))
        self.assertEqual(str(evaluate("(3/4) × 20 ÷ 5")), "3")

    def test_rejects_code(self):
        for bad in ("__import__('os')", "2**9999", "1/0", "x", "", "True", "1" * 500, "(" * 150, "1e999999999", "1_0", "1+1 # hello", "1j"):
            with self.assertRaises(ValueError, msg=bad):
                evaluate(bad)

    def test_answers_for_people(self):
        self.assertEqual(for_people("99/2", "money"), "49.5")
        self.assertEqual(for_people("3/8", "fractions"), "3/8")
        self.assertEqual(for_people("10/3", "ratio"), "10/3")

    def test_inspection(self):
        self.assertEqual(inspect_questions(GOOD, 1), [])
        self.assertTrue(inspect_questions([GOOD[0] | {"answer": "3"}], 1))
        self.assertTrue(inspect_questions(GOOD * 2, 2))
        self.assertTrue(inspect_questions("junk", 1))


class Scenarios(unittest.TestCase):
    def run_scenario(self, name):
        world = World(Replay(), seed=SEED)
        result = SCENARIOS[name](world)
        self.assertTrue(world.network.ledger.is_intact())
        return world, result

    def test_teamwork(self):
        world, result = self.run_scenario("teamwork")
        self.assertEqual(len(set(result["worksheet"]["team"])), 3)
        self.assertEqual(len(result["worksheet"]["questions"]), 4)
        self.assertGreater(world.asha.trust, trust.START)
        closed = next(e for e in world.network.ledger.entries if e["action"] == "close_job")
        self.assertEqual(len(closed["data"]["agreed"]), 6)

    def test_dashboard_shows_only_key_moments(self):
        world, _ = self.run_scenario("teamwork")
        shown = [e["action"] for e in world.network.ledger.entries if is_key_moment(e, True)]
        self.assertEqual(shown, ["planned", "post_job", "accept_job", "post_job", "accept_job", "close_job"])

    def test_impersonation(self):
        world, result = self.run_scenario("impersonation")
        self.assertFalse(result["attack_succeeded"])
        self.assertEqual((result["trust_after"], world.asha.trust), (0, trust.START))

    def test_fake_reviews(self):
        _, result = self.run_scenario("fake-reviews")
        self.assertFalse(result["attack_succeeded"])
        self.assertEqual(result["trust_after_separate_owner_accounts"], trust.START)

    def test_bad_work(self):
        _, result = self.run_scenario("bad-work")
        self.assertFalse(result["attack_succeeded"])
        self.assertEqual(result["trust_after"], 0)
        self.assertIn("Asha Writer", result["worksheet"]["team"])


class ScriptedModel:
    """Gives fixed replies, in order."""

    name = "scripted"

    def __init__(self, *replies):
        self.replies = list(replies)

    def ask(self, prompt, schema):
        return self.replies.pop(0)


class Requests(unittest.TestCase):
    def test_unsuitable_request_is_declined_and_nobody_is_hired(self):
        world = World(ScriptedModel({"group": "something else"}))
        self.assertFalse(SCENARIOS["teamwork"](world, "a poem about the sea")["success"])
        self.assertEqual(world.network.jobs, {})

    def test_question_count_is_kept_in_range(self):
        details = {"level": "x", "theme": "x", "title": "x"}
        for asked, expected in ((0, 4), (1, 3), (5, 5), (20, 6)):
            world = World(ScriptedModel({"group": "money"}, {"asked_for": asked, **details}))
            self.assertEqual(world.planner.plan("x")["count"], expected)


    def test_money_answers_can_be_paid(self):
        drafts = [{"question": "Share 4 pounds between 6?", "working": "4 / 6"}, {"question": "Share 5 pounds between 4?", "working": "5 / 4"}]
        self.assertEqual([q["answer"] for q in Writer._usable(drafts, [], "money")], ["5/4"])
        self.assertEqual(len(Writer._usable(drafts, [], "fractions")), 2)

    def test_writer_that_admits_failure_keeps_its_trust(self):
        broken = {"questions": [{"question": "Q", "working": "1/0"}]}
        world = World(ScriptedModel({"group": "money"}, {"asked_for": 3, "level": "x", "theme": "x", "title": "x"},
                                    *[broken] * 6))
        self.assertFalse(SCENARIOS["teamwork"](world, "x")["success"])
        self.assertEqual((world.asha.trust, world.bilal.trust), (trust.START, trust.START))


class Changes(unittest.TestCase):
    SHEET = {"title": "T", "topic": "money", "level": "class 6", "theme": "shops", "team": ["Priya Planner"],
             "questions": [{"question": f"Old {n}", "working": f"{n}", "answer": f"{n}"} for n in (1, 2, 3)]}

    def change(self, checker_right: bool):
        drafts = [{"question": f"New question {n}: what is {n} + 1?", "working": f"{n} + 1"} for n in (1, 2, 3)]
        world = World(ScriptedModel({"questions": drafts}), seed=SEED)
        world.checker._solve = world.dina._solve = lambda question: str(int(question.split()[2][:-1]) + 1) if question.startswith("New") and checker_right \
            else "999" if question.startswith("New") else self.spot_answer
        make = network_module.make_spot_check
        def remember(rng):
            question, self.spot_answer = make(rng)
            return question, self.spot_answer
        with mock.patch.object(network_module, "make_spot_check", remember):
            return world, change_questions(world, self.SHEET, [2], "make it harder")

    def test_only_the_chosen_question_changes(self):
        world, result = self.change(checker_right=True)
        self.assertEqual([q["question"][:3] for q in result["worksheet"]["questions"]], ["Old", "New", "Old"])
        self.assertEqual(result["changed"], [2])
        self.assertIn("Dina Checker", result["worksheet"]["team"])       # money is her subject

    def test_unchecked_changes_are_never_used(self):
        world, result = self.change(checker_right=False)
        self.assertEqual(result["worksheet"], self.SHEET)
        self.assertTrue(result["change_failed"])


class Rules(unittest.TestCase):
    def setUp(self):
        self.world = World(Replay(), seed=SEED)
        self.net = self.world.network

    def hire(self, client, worker):
        return client.do("post_job", "test", kind=WRITE, worker=worker.id, spec=SPEC)

    def checked_job(self, client, worker, *answers):
        """Hire `worker`, then have one checker per answer look at the result. Each passes its own spot check."""
        job = self.hire(client, worker)
        for answer in answers or ["2"]:
            checker = self.world.checker if not self.net._checks_of(job.id) else self.world.dina

            def solve(check, answer=answer):
                position, right = self.net._spot_checks[check.id]
                return [right if n == position else answer for n in range(2)]
            checker.work = solve
            client.do("post_job", "check", kind=SOLVE, worker=checker.id, about=job.id)
        return job

    # ---- holes found by attacking our own network ----

    def test_an_impossible_order_cannot_make_an_honest_writer_look_bad(self):
        stranger = newcomer(self.world, "A")
        for count in (-1, 0, 99, "4", True, None):
            with self.assertRaises(Refused, msg=count):
                stranger.do("post_job", "x", kind=WRITE, worker=self.world.asha.id, spec=SPEC | {"count": count})
        self.assertEqual(self.world.asha.trust, trust.START)

    def test_two_friends_cannot_praise_each_other_to_the_top(self):
        eve, carl = newcomer(self.world, "Eve"), newcomer(self.world, "Carl")
        self.net._change_trust(eve.id, 10, "honest work")
        for _ in range(30):
            for client, worker in ((eve, carl), (carl, eve)):
                job = self.checked_job(client, worker)
                client.do("close_job", "great", job=job.id, accept=True)
                client.do("review", "great", about=worker.id, job=job.id, stars=5)
        self.assertLessEqual(max(eve.trust, carl.trust), 30)

    def test_unchecked_work_earns_nothing(self):
        a = newcomer(self.world, "A")
        job = self.hire(self.world.planner, a)
        self.world.planner.do("close_job", "ok", job=job.id, accept=True)
        self.world.planner.do("review", "great", about=a.id, job=job.id, stars=5)
        self.assertEqual(a.trust, trust.START)

    def test_one_checker_alone_cannot_get_a_writer_punished(self):
        a, planner, chen = newcomer(self.world, "A"), self.world.planner, self.world.checker
        job = self.checked_job(planner, a, "999")
        planner.do("close_job", "bad", job=job.id, accept=False)
        planner.do("review", "bad", about=a.id, job=job.id, stars=1)
        self.assertEqual(a.trust, trust.START)
        job = self.checked_job(planner, a, "999", "2")       # the second checker sides with the writer
        planner.do("close_job", "fine", job=job.id, accept=True)
        self.assertGreater(a.trust, trust.START)
        self.assertEqual(chen.trust, trust.START + 7.5)      # paid for the first job only, and not punished for this one

    def test_two_checkers_agreeing_is_proof(self):
        a, planner = newcomer(self.world, "A"), self.world.planner
        job = self.checked_job(planner, a, "999", "999")
        planner.do("close_job", "bad", job=job.id, accept=False)
        self.assertLess(a.trust, trust.START)

    def test_a_client_cannot_use_its_own_checker(self):
        owner = KeyPair()
        client, checker = (Canned(self.net, name, "Same Owner", owner, {SOLVE: TOPICS}, ["work", "hire"]) for name in ("Client", "Helper"))
        job = self.hire(client, newcomer(self.world, "A"))
        with self.assertRaisesRegex(Refused, "same owner"):
            client.do("post_job", "check", kind=SOLVE, worker=checker.id, about=job.id)

    def test_praise_for_failed_work_is_worth_nothing(self):
        a = newcomer(self.world, "A")
        a.work = mock.Mock(side_effect=RuntimeError("no"))
        job = self.hire(self.world.planner, a)
        self.world.planner.do("review", "great", about=a.id, job=job.id, stars=5)
        self.assertEqual((job.status, a.trust), ("failed", trust.START))

    def test_a_crash_after_handing_in_does_not_undo_the_result(self):
        chen = self.world.checker
        work = self.net._workers[chen.id]

        def hand_in_then_crash(job):
            work(job)
            raise RuntimeError("late crash")
        self.net._workers[chen.id] = hand_in_then_crash
        job = self.checked_job(self.world.planner, newcomer(self.world, "A"))
        self.assertEqual(self.net._checks_of(job.id)[0].status, "passed")

    def test_a_stopped_agent_cannot_join_again_with_its_key(self):
        a = newcomer(self.world, "A")
        self.net.set_stopped(True, a.id)
        with self.assertRaisesRegex(Refused, "already belongs"):
            Canned(self.net, "New Name", "New Owner", KeyPair(), {WRITE: TOPICS}, ["work"], keys=a.keys)

    def test_bad_profiles_are_refused(self):
        keys, owner = KeyPair(), KeyPair()
        good = {"name": "Zed", "owner": "Zed Ltd", "owner_key": owner.public, "public_key": keys.public, "skills": {WRITE: TOPICS}, "permissions": ["work"]}
        for change in ({"name": "\u0410sha Writer"}, {"name": "human"}, {"name": "BiIal Writer"}, {"name": " "}, {"history": []}, {"trust": 99}, {"id": "x"}, {"stopped": False},
                       {"skills": [WRITE]}, {"skills": {WRITE: None}}, {"permissions": ["god"]}, {"owner_key": owner.public.upper()}, {"owner": None}):
            card = good | change
            with self.assertRaises(Refused, msg=change):
                self.net.register(card, keys.sign(card), owner.sign(card))
        with self.assertRaises(Refused):
            self.net.register(None, "", "")
        self.net.register(good, keys.sign(good), owner.sign(good))

    def test_malformed_messages_are_refused_and_logged(self):
        a = newcomer(self.world, "A")
        good = seal(a.keys, a.id, "search", {"skill": SOLVE}, "hi")
        for change in ({"sender": []}, {"nonce": {}}, {"action": ["search"]}, {"signature": None}, {"body": None}, {"why": 5}):
            with self.assertRaises(Refused, msg=change):
                a.session.send(dataclasses.replace(good, **change))
        self.assertEqual(sum(e["action"] == "refused" for e in self.net.ledger.entries), 6)

    def test_agents_that_never_finish_drop_down_the_list(self):
        def give_up(job):
            raise RuntimeError("no")
        lazy = newcomer(self.world, "Lazy")
        lazy.work = give_up
        self.assertEqual(self.world.planner.choose_partner(WRITE, "ratio")["name"], "Lazy")
        self.hire(self.world.planner, lazy)
        self.assertNotEqual(self.world.planner.choose_partner(WRITE, "ratio")["name"], "Lazy")
        self.assertEqual(lazy.trust, trust.START)
        silent = newcomer(self.world, "Silent")
        self.net._workers[silent.id] = lambda job: None
        self.assertEqual(self.hire(self.world.planner, silent).status, "failed")

    def test_a_stranger_cannot_make_an_agent_look_unreliable(self):
        stranger, asha = newcomer(self.world, "Stranger"), self.world.asha
        asha.work = mock.Mock(side_effect=RuntimeError("impossible order"))
        for _ in range(3):
            self.hire(stranger, asha)
        self.assertEqual(self.net._unfinished(self.world.planner.id, asha.id), 0)
        self.assertEqual(self.net._unfinished(stranger.id, asha.id), 3)

    def test_a_specialist_newcomer_beats_a_famous_generalist(self):
        self.net._change_trust(self.world.asha.id, 70, "years of good fractions")
        self.assertEqual(self.world.planner.choose_partner(WRITE, "area")["name"], "Bilal Writer")

    def test_replayed_and_edited_messages_are_refused(self):
        a = newcomer(self.world, "A")
        message = seal(a.keys, a.id, "search", {"skill": SOLVE}, "hi")
        a.session.send(message)
        with self.assertRaisesRegex(Refused, "already used"):
            a.session.send(message)
        fresh = seal(a.keys, a.id, "search", {"skill": SOLVE}, "hi")
        fresh.body["skill"] = WRITE
        with self.assertRaisesRegex(Refused, "bad signature"):
            a.session.send(fresh)

    def test_permissions_are_enforced(self):
        a = newcomer(self.world, "A", ["work"])
        with self.assertRaisesRegex(Refused, "not allowed to hire"):
            self.hire(a, self.world.asha)

    def test_new_agent_cannot_wash_away_owners_bad_record(self):
        owner = KeyPair()
        a = newcomer(self.world, "A", owner_keys=owner)
        a.result = [GOOD[0] | {"answer": "3"}]
        self.hire(self.world.planner, a)
        self.assertEqual(a.trust, 0)
        card_twin = Canned(self.net, "B", "A owner", owner, {WRITE: TOPICS}, ["work"])
        self.assertEqual(card_twin.trust, 0)
        with self.assertRaisesRegex(Refused, "too low"):
            self.hire(self.world.planner, card_twin)

    def test_one_job_gives_one_review_and_repeat_gains_shrink(self):
        a, planner = newcomer(self.world, "A"), self.world.planner
        gains = []
        for _ in range(3):
            before, job = a.trust, self.checked_job(planner, a)
            planner.do("close_job", "ok", job=job.id, accept=True)
            gains.append(a.trust - before)
        self.assertTrue(gains[0] > gains[1] > gains[2] > 0)
        planner.do("review", "ok", about=a.id, job=job.id, stars=5)
        with self.assertRaisesRegex(Refused, "fake review"):
            planner.do("review", "again", about=a.id, job=job.id, stars=5)

    def test_rejection_needs_evidence(self):
        job = self.hire(self.world.planner, newcomer(self.world, "A"))
        with self.assertRaisesRegex(Refused, "evidence"):
            self.world.planner.do("close_job", "I say it is bad", job=job.id, accept=False)

    def test_lazy_checker_fails_spot_check(self):
        lazy = newcomer(self.world, "Lazy", skill=SOLVE)
        lazy.result = ["1", "1"]
        job = self.hire(self.world.planner, newcomer(self.world, "A"))
        check = self.world.planner.do("post_job", "check", kind=SOLVE, worker=lazy.id, about=job.id)
        self.assertEqual(check.status, "failed")
        self.assertEqual(lazy.trust, trust.START + trust.FAILED_SPOT_CHECK)

    def test_stop_one_and_stop_all(self):
        a, planner = newcomer(self.world, "A"), self.world.planner
        self.net.set_stopped(True, a.id)
        self.assertEqual(self.hire(planner, a).status, "failed")
        self.net.set_stopped(False, a.id)
        self.assertEqual(self.hire(planner, a).status, "delivered")
        self.net.set_stopped(True)
        with self.assertRaises(Stopped):
            planner.make_worksheet("anything")

    def test_stop_during_work_discards_the_result(self):
        a = newcomer(self.world, "A")
        a.work = lambda job: self.net.set_stopped(True, a.id) or GOOD
        job = self.hire(self.world.planner, a)
        self.assertEqual((job.status, job.result), ("failed", None))

    def test_editing_the_log_is_detected(self):
        self.net.ledger.entries[2]["why"] = "nothing to see here"
        self.assertFalse(self.net.ledger.is_intact())

    def test_a_saved_log_proves_who_said_what(self):
        def words(entries):
            signed = next(e for e in entries if "signed" in e["data"])
            signed["why"] = signed["data"]["signed"]["why"] = "I never said this"

        def speaker(entries):
            next(e for e in entries if "signed" in e["data"])["actor"] = "Bilal Writer"

        def second_key(entries):        # a second "Asha", with the forger's own key
            forger = KeyPair()
            joined = json.loads(json.dumps(next(e for e in entries if e["actor"] == "Asha Writer")))
            joined["data"]["card"]["public_key"] = forger.public
            joined["data"]["signature"] = forger.sign(joined["data"]["card"])
            message = seal(forger, joined["data"]["id"], "review", {}, "I confess")
            entries += [joined, joined | {"action": "review", "why": "I confess", "data": {"signed": dataclasses.asdict(message)}}]

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "log.jsonl"
            SCENARIOS["teamwork"](World(Replay(), Ledger(path), SEED))
            real = path.read_text(encoding="utf-8")
            self.assertEqual(check_file(path)["problems"], [])
            for forge in (words, speaker, second_key):
                log, before = Ledger(), "start"
                log.entries = [json.loads(line) for line in real.splitlines()]
                forge(log.entries)
                for seq, entry in enumerate(log.entries, 1):       # a careful forger works out every hash again
                    entry["seq"], entry["prev"] = seq, before
                    before = entry["hash"] = log._hash({k: v for k, v in entry.items() if k != "hash"})
                self.assertTrue(log.is_intact())
                path.write_text("\n".join(json.dumps(e) for e in log.entries), encoding="utf-8")
                self.assertTrue(check_file(path)["problems"], forge.__name__)
            path.write_text(real[:-20], encoding="utf-8")
            self.assertEqual(check_file(path)["problems"], ["part of the file cannot be read"])

    def test_odd_text_cannot_crash_the_network_or_spoil_the_log(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "log.jsonl"
            a = newcomer(World(Replay(), Ledger(path), SEED), "A")
            a.do("search", "a line\u2028break", skill=SOLVE)
            for body, why in (({"skill": SOLVE, 2: 1}, "x"), ({"skill": SOLVE}, "\ud800")):
                with self.assertRaises(Refused):
                    a.session.send(dataclasses.replace(seal(a.keys, a.id, "search", {}, "x"), body=body, why=why))
            with self.assertRaises(Refused):
                a.session.send(dataclasses.replace(seal(a.keys, a.id, "search", {}, "x"), sender="\ud800"))
            self.assertEqual(check_file(path)["problems"], [])

    def test_spot_check_answers_are_correct_shapes(self):
        for seed in range(50):
            question, answer = make_spot_check(random.Random(seed))
            self.assertGreater(evaluate(answer), 0, question)


if __name__ == "__main__":
    unittest.main()
