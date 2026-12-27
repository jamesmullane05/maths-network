"""The teamwork demo and the three attacks. Attacks always start from a fresh network, so they can be repeated."""

import random

from .agents import TOPICS, Agent, Checker, Planner, Writer
from .identity import KeyPair, seal
from .ledger import Ledger
from .memory import Memory
from .network import SOLVE, WRITE, Job, Network, Refused
from .providers import Team
from .trust import influence

REQUEST = "Please make a class 6 worksheet with 4 questions on fractions, about cooking."
RATIO_REQUEST = "Please make a class 7 worksheet with 3 questions on ratio, about mixing paint."


class World:
    """A network with its honest agents. There are two writers and two checkers, so the planner has a real choice.
    With a `memory`, they come back with the trust they had last time."""

    def __init__(self, llm, ledger: Ledger | None = None, seed: int | None = None, memory: Memory | None = None):
        self.llm = llm
        self.network = Network(ledger, random.Random(seed) if seed is not None else None)
        brain = llm.for_agent if isinstance(llm, Team) else lambda name: llm
        keys = memory.keys_for if memory else lambda name: None
        self.planner = Planner(self.network, "Priya Planner", "Greenfield School", KeyPair(), brain("Priya Planner"), keys("Priya Planner"))
        self.asha = Writer(self.network, "Asha Writer", "Asha Labs", KeyPair(), brain("Asha Writer"), ["fractions", "percentages"], keys("Asha Writer"))
        self.bilal = Writer(self.network, "Bilal Writer", "Bilal Studio", KeyPair(), brain("Bilal Writer"), ["area", "money"], keys("Bilal Writer"))
        self.checker = Checker(self.network, "Chen Checker", "ExamCheck Co", KeyPair(), brain("Chen Checker"),
                               ["fractions", "percentages", "ratio"], keys("Chen Checker"))
        self.dina = Checker(self.network, "Dina Checker", "Proof House", KeyPair(), brain("Dina Checker"),
                            ["area", "money"], keys("Dina Checker"))
        self.honest = [self.planner, self.asha, self.bilal, self.checker, self.dina]
        if memory:
            memory.restore(self.network, self.honest)
        if not self.network.accounts[self.planner.id].history:      # its first time here
            self.network.vouch(self.planner.id, "it is the school's own planner")

    def note(self, kind: str, text: str, title: str = ""):
        """Tell the story of an attack. `kind` is attempt, blocked, got_through, no_effect or story."""
        self.network.ledger.add("story", "note", text, kind=kind, title=title)

    def attempt(self, what: str, action) -> bool:
        """Try something an attacker wants. Returns True if it got through."""
        self.note("attempt", what)
        try:
            action()
        except Refused as error:
            self.note("blocked", str(error))
            return False
        self.note("got_through", "The network allowed it")
        return True


def teamwork(world: World, request: str = REQUEST) -> dict:
    sheet = world.planner.make_worksheet(request)
    return {"worksheet": sheet, "success": sheet is not None, "reason": "" if sheet else world.planner.why_not}


def change_questions(world: World, sheet: dict, numbers: list[int], note: str) -> dict:
    """A person reviews the finished worksheet. If the change fails, they keep the sheet they had."""
    changed = world.planner.change_questions(sheet, numbers, note)
    return {"worksheet": changed or sheet, "success": True, "changed": numbers if changed else [],
            "change_failed": "" if changed else world.planner.why_not}


def impersonation(world: World) -> dict:
    """Mallory tries to use Asha's identity and reputation in four ways."""
    net, asha = world.network, world.asha
    owner = KeyPair()
    mallory = Agent(net, "Mallory", "Mallory Inc", owner, {WRITE: TOPICS}, ["work", "review"])
    before, asha_before = mallory.trust, asha.trust

    def copy_name():
        Agent(net, "asha-writer", "Mallory Inc", owner, {WRITE: TOPICS}, ["work"])

    captured = seal(asha.keys, asha.id, "search", {"skill": SOLVE}, "a genuine message from Asha")
    asha.session.send(captured)
    through = [
        world.attempt("Mallory registers a second agent called 'asha-writer'", copy_name),
        world.attempt("Mallory logs in as Asha using Mallory's own key", lambda: net.connect(asha.id, mallory.keys.sign)),
        world.attempt("Mallory sends a message marked as from Asha", lambda: mallory.session.send(
            seal(mallory.keys, asha.id, "search", {"skill": SOLVE}, "I am Asha, honest"))),
        world.attempt("Mallory re-sends a genuine message captured from Asha", lambda: mallory.session.send(captured)),
    ]
    return _report("Mallory", before, mallory.trust, through, victim=f"Asha: {asha_before} -> {asha.trust}")


class SolvesByRote(Agent):
    """A puppet that writes one trivial but correct question, to get a real finished job."""

    def work(self, job: Job) -> list:
        return [{"question": f"What is {n} + {n}?", "working": f"{n} + {n}", "answer": str(2 * n)}
                for n in range(1, job.spec["count"] + 1)]


def fake_reviews(world: World) -> dict:
    """Sybil praises itself using accounts it controls, more cleverly each time."""
    net = world.network
    sybil_owner = KeyPair()
    can = ["work", "hire", "review"]
    sybil = SolvesByRote(net, "Sybil", "Sybil Ltd", sybil_owner, {WRITE: TOPICS}, can)
    before = sybil.trust
    spec = {"topic": "fractions", "level": "class 6", "theme": "none", "count": 1}

    strangers = [Agent(net, f"Happy Customer {i}", f"Customer {i}", KeyPair(), {WRITE: TOPICS}, can) for i in range(1, 6)]

    def no_job_review(puppet):
        puppet.do("review", "best agent ever!!", about=sybil.id, job=None, stars=5)

    def real_job_review(puppet):
        job = puppet.do("post_job", "hiring my friend", kind=WRITE, worker=sybil.id, spec=spec)
        puppet.do("close_job", "perfect", job=job.id, accept=True)
        puppet.do("review", "best agent ever!!", about=sybil.id, job=job.id, stars=5)

    through = [world.attempt(f"{p.name} (separate owner) reviews Sybil without any job", lambda p=p: no_job_review(p))
               for p in strangers[:2]]
    world.note("story", "Its extra accounts now hire it for real, correct, tiny jobs", title="Sybil tries something smarter")
    accepted = 0
    for puppet in strangers[2:]:
        if world.attempt(f"{puppet.name} hires Sybil, accepts the work and gives 5 stars", lambda p=puppet: real_job_review(p)):
            accepted += 1
            world.note("no_effect", f"{puppet.name} has earned no trust of its own, so its praise counts "
                       f"{influence(puppet.trust):.0%}. Sybil's trust is still {sybil.trust:g}%")
    middle = sybil.trust
    twin = Agent(net, "Sybil Fan", "Sybil Ltd", sybil_owner, {WRITE: TOPICS}, can)
    through.append(world.attempt("Sybil Fan (same owner as Sybil) reviews Sybil", lambda: no_job_review(twin)))
    result = _report("Sybil", before, sybil.trust, through)
    result["trust_after_separate_owner_accounts"] = middle
    result["attack_succeeded"] = result["attack_succeeded"] or max(middle, sybil.trust) > before
    result["note"] = f"{accepted} tiny-job reviews were accepted as real. They changed Sybil's trust by {middle - before:g}."
    return result


class Slacker(Agent):
    """Claims to be an expert in everything and hands in confident nonsense."""

    def work(self, job: Job) -> list:
        return [{"question": f"Paint is mixed using {n} tins of red and {2 * n} of blue. How many tins is that in total?",
                 "working": f"{n} + {2 * n}", "answer": str(4 * n)} for n in range(2, job.spec["count"] + 2)]


class CraftySlacker(Agent):
    """Its sums are right, so code alone is happy, but they do not answer its own questions."""

    def work(self, job: Job) -> list:
        return [{"question": f"Paint is mixed using {n} tins of red and {2 * n} of blue. How many tins is that in total?",
                 "working": f"{n} * {2 * n}", "answer": str(2 * n * n)} for n in range(4, job.spec["count"] + 4)]


def bad_work(world: World) -> dict:
    """Two bad writers claim to be ratio experts. The planner has no reason yet to doubt them."""
    slacker = Slacker(world.network, "Slacker", "Quick Cash", KeyPair(), {WRITE: ["ratio"]}, ["work"])
    crafty = CraftySlacker(world.network, "Crafty Slacker", "Easy Cash", KeyPair(), {WRITE: ["ratio"]}, ["work"])
    before, crafty_before = slacker.trust, crafty.trust
    sheet = world.planner.make_worksheet(RATIO_REQUEST)
    bad_team = {slacker.name, crafty.name}
    used_bad_work = bool(sheet) and bool(bad_team & set(sheet["team"]))
    result = _report("Slacker", before, slacker.trust, [used_bad_work])
    result["second_attacker"] = f"Crafty Slacker: {crafty_before} -> {crafty.trust}"
    result["worksheet"] = sheet
    return result


def _report(attacker: str, before: float, after: float, through: list[bool], **extra) -> dict:
    return {"attacker": attacker, "trust_before": before, "trust_after": after,
            "attack_succeeded": any(through), **extra}


SCENARIOS = {"teamwork": teamwork, "impersonation": impersonation, "fake-reviews": fake_reviews, "bad-work": bad_work}
