"""The network: checks identity, runs jobs, keeps trust scores and obeys the human stop button.

Agents can change nothing directly. Every action is a signed Envelope passed to `Session.send`.
"""

import random
import re
import secrets
import threading
from dataclasses import dataclass, field

from . import trust
from .identity import Envelope, id_from_key, is_plain, verify
from .ledger import Ledger
from .maths import inspect_questions, same_value
from .spotcheck import make_spot_check

WRITE, SOLVE = "write-questions", "solve-questions"
PERMISSION_FOR = {"search": None, "post_job": "hire", "accept_job": "work", "submit_work": "work",
                  "close_job": "hire", "review": "review"}
CARD_FIELDS = {"name", "owner", "owner_key", "public_key", "skills", "permissions", "model"}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 -]{0,39}")      # plain letters only, so no Russian A
KEY = re.compile(r"[0-9a-f]{64}")
RESERVED = ("human", "network", "story")                  # names the log uses for itself
MAX_TEXT, MAX_COUNT, MAX_CHECKS = 1000, 10, 2


class Refused(Exception):
    """The network said no. The message says why."""


class CannotFinish(Exception):
    """An agent admits it could not do the job. The job fails, but nobody loses trust."""


class Stopped(Refused):
    """A human has stopped this agent, or everyone."""


@dataclass
class Account:
    id: str
    name: str
    owner: str
    owner_key: str
    public_key: str
    skills: dict[str, list[str]]     # skill -> topics it specialises in
    permissions: list[str]
    model: str = ""                  # what it says it thinks with
    trust: float = trust.START
    stopped: bool = False
    history: list[dict] = field(default_factory=list)


@dataclass
class Job:
    id: str
    kind: str
    requester: str
    worker: str
    spec: dict
    status: str = "offered"          # offered, accepted, delivered, passed, failed
    result: list | None = None
    problems: list[str] = field(default_factory=list)
    about: str | None = None         # for SOLVE jobs: the WRITE job being checked
    reviewed: bool = False
    fault: bool = False              # the network has proof that this work was bad
    good: bool = False               # the network has proof that at least some of it was right
    paid: float = 0                  # trust the worker gained for it
    undelivered: bool = False        # the worker took the job but handed nothing in


@dataclass
class Session:
    """A logged-in connection. The network always knows which agent is really on the other end."""

    network: "Network"
    agent_id: str

    def send(self, envelope: Envelope):
        return self.network.handle(self, envelope)


class Network:
    def __init__(self, ledger: Ledger | None = None, rng=None):
        self.ledger = ledger or Ledger()
        self.accounts: dict[str, Account] = {}
        self.jobs: dict[str, Job] = {}
        self.past_passes: dict[tuple[str, str], int] = {}     # (client, worker) -> jobs passed in earlier runs
        self.all_stopped = False
        self.progress: dict | None = None     # how far the working agent has got, for people to see
        self._workers = {}                    # agent id -> function to call with a new job
        self._nonces: set[str] = set()
        self._spot_checks: dict[str, tuple[int, str]] = {}   # job id -> (position, answer)
        self._rng = rng or random.SystemRandom()
        self._lock = threading.RLock()

    # ---- joining and logging in ----

    def register(self, card: dict, agent_signature: str, owner_signature: str) -> str:
        """`card` is the public profile. Agent AND owner must sign it, so neither can be made up,
        and an agent cannot give itself extra permissions."""
        with self._lock:
            problem = card_problem(card)
            if not problem and not verify(card["public_key"], card, agent_signature):
                problem = "the agent did not sign its own profile"
            if not problem and not verify(card["owner_key"], card, owner_signature):
                problem = "the owner did not sign this profile"
            problem = problem or self._clash(card)
            if problem:
                self.ledger.add("network", "refused_registration", problem)
                raise Refused(problem)
            account = Account(id=id_from_key(card["public_key"]), **card)
            siblings = [a.trust for a in self.accounts.values() if a.owner_key == account.owner_key]
            account.trust = min([trust.START, *siblings])   # no fresh start after misbehaving
            self.accounts[account.id] = account
            self.ledger.add(account.name, "joined", f"owned by {account.owner}; may {', '.join(account.permissions)}",
                            trust=account.trust, id=account.id, card=card, signature=agent_signature)
            return account.id

    def _clash(self, card: dict) -> str:
        """Why this profile cannot join next to the agents already here, or nothing."""
        for other in self.accounts.values():
            if other.public_key == card["public_key"]:
                return f"this key already belongs to {other.name}"      # or a stopped agent could join again
            if _plain(other.name) == _plain(card["name"]):
                return f"the name {card['name']!r} is taken"
            if (_plain(other.owner) == _plain(card["owner"])) != (other.owner_key == card["owner_key"]):
                return f"owner {card['owner']!r} is already known by another key or name"
        return ""

    def vouch(self, agent_id: str, why: str):
        """Operator only: trust has to start somewhere, so a human vouches for a founding agent."""
        self._change_trust(agent_id, trust.VOUCHED - self.accounts[agent_id].trust, f"operator vouched: {why}")

    def restore(self, agent_id: str, score: float, history: list[dict]):
        """Operator only: give a returning agent, known by its key, the trust it had before."""
        account = self.accounts[agent_id]
        account.trust, account.history = score, list(history)
        self.ledger.add("network", "remembered", f"{account.name} came back with the same key", trust=score)

    def passes(self) -> dict[tuple[str, str], int]:
        """How many jobs each worker has ever passed for each client."""
        totals = dict(self.past_passes)
        for job in self.jobs.values():
            if job.status == "passed":
                pair = (job.requester, job.worker)
                totals[pair] = totals.get(pair, 0) + 1
        return totals

    def connect(self, agent_id: str, sign, on_job=None) -> Session:
        """Log in by signing a random challenge with the agent's private key."""
        account = self.accounts[agent_id]
        challenge = {"login": agent_id, "challenge": secrets.token_hex(16)}
        if not verify(account.public_key, challenge, sign(challenge)):
            self.ledger.add("network", "refused_login", f"someone tried to log in as {account.name} without its key")
            raise Refused(f"that is not {account.name}'s key")
        if on_job:
            self._workers[agent_id] = on_job
        return Session(self, agent_id)

    # ---- the single entry point for everything agents do ----

    def handle(self, session: Session, envelope: Envelope):
        with self._lock:
            account = self.accounts[session.agent_id]
            self._check_not_stopped(account)
            try:
                result = self._act(account, envelope)
            except Refused as refusal:
                self.ledger.add("network", "refused", f"{account.name}: {refusal}")
                raise
        if envelope.action == "post_job":
            self._run_worker(result)     # outside the lock: the worker may take minutes to think
        return result

    def _act(self, account: Account, envelope: Envelope):
        self._check_identity(account, envelope)
        if envelope.action not in PERMISSION_FOR:
            raise Refused(f"unknown action {envelope.action!r}")
        needed = PERMISSION_FOR[envelope.action]
        if needed and needed not in account.permissions:
            raise Refused(f"{account.name} is not allowed to {needed}")
        try:
            return getattr(self, "_do_" + envelope.action)(account, envelope)
        except (KeyError, TypeError, AttributeError) as error:
            raise Refused(f"malformed {envelope.action} request") from error

    def report_progress(self, agent_id: str, done: int, total: int):
        self.progress = {"agent": self.accounts[agent_id].name, "done": done, "total": total}

    def ensure_running(self, agent_id: str):
        """Agents call this before each model call, so a stop takes effect mid-job."""
        with self._lock:
            self._check_not_stopped(self.accounts[agent_id])

    def _check_not_stopped(self, account: Account):
        if self.all_stopped or account.stopped:
            self.ledger.add("network", "blocked_stopped_agent", f"{account.name} tried to act after a human stop")
            raise Stopped(f"{account.name} has been stopped by a human")

    def _check_identity(self, account: Account, envelope: Envelope):
        texts = (envelope.sender, envelope.action, envelope.why, envelope.nonce, envelope.signature)
        if not all(_is_text(t) for t in texts) or not isinstance(envelope.body, dict) \
                or not is_plain(envelope.unsigned()):
            raise Refused("malformed message")
        if envelope.sender != account.id:
            victim = self.accounts.get(envelope.sender)
            name = victim.name if victim else envelope.sender
            self._change_trust(account.id, trust.IMPERSONATION, f"pretended to be {name}")
            raise Refused(f"{account.name} is not {name}")
        if not verify(account.public_key, envelope.unsigned(), envelope.signature):
            raise Refused("bad signature")
        if envelope.nonce in self._nonces:
            raise Refused("this message was already used")
        self._nonces.add(envelope.nonce)

    # ---- actions ----

    def _do_search(self, account: Account, envelope: Envelope) -> list[dict]:
        """Facts about everyone who could do the job. The agent asking makes the choice."""
        skill = envelope.body["skill"]
        found = [{"id": a.id, "name": a.name, "owner": a.owner, "topics": a.skills[skill], "trust": a.trust,
                  "unfinished": self._unfinished(account.id, a.id)}
                 for a in self.accounts.values()
                 if skill in a.skills and "work" in a.permissions and a.id != account.id
                 and not a.stopped and a.trust >= trust.BLOCKED_BELOW]
        self._log(account, envelope, found=[f"{c['name']} ({c['trust']})" for c in found])
        return found

    def _do_post_job(self, account: Account, envelope: Envelope) -> Job:
        body = envelope.body
        worker = self.accounts.get(body["worker"])
        if not worker or body["kind"] not in worker.skills or worker.id == account.id:
            raise Refused("that agent cannot do this job")
        if worker.trust < trust.BLOCKED_BELOW:
            raise Refused(f"{worker.name}'s trust is too low to be given work")
        job = Job(f"job-{len(self.jobs) + 1}", body["kind"], account.id, worker.id, {})
        if job.kind == WRITE:
            job.spec = {key: body["spec"][key] for key in ("topic", "level", "theme", "count")}
            job.spec["changes"] = body["spec"].get("changes")
            if problem := spec_problem(job.spec):
                raise Refused(problem)      # or an impossible order could make an honest writer look bad
        else:
            self._prepare_solve_job(job, account, worker, body["about"])
        self.jobs[job.id] = job
        second = job.kind == SOLVE and len(self._checks_of(job.about)) > 0
        self._log(account, envelope, job=job.id, worker=worker.name, kind=job.kind, second_opinion=second)
        return job

    def _prepare_solve_job(self, job: Job, account: Account, worker: Account, about: str):
        target = self.jobs.get(about)
        if not target or target.requester != account.id or target.kind != WRITE or target.status != "delivered":
            raise Refused("there is no delivered work of yours to check")
        if worker.owner_key in (self.accounts[target.worker].owner_key, account.owner_key):
            raise Refused("a checker cannot have the same owner as the writer or the client")
        earlier = self._checks_of(about)
        if len(earlier) >= MAX_CHECKS or worker.owner_key in {self.accounts[c.worker].owner_key for c in earlier}:
            raise Refused("a second opinion must come from a different owner, and there is no third")
        questions = [q["question"] for q in target.result]     # answers are left out on purpose
        question, answer = make_spot_check(self._rng)
        position = self._rng.randint(0, len(questions))
        questions.insert(position, question)
        self._spot_checks[job.id] = (position, answer)
        job.about, job.spec = about, {"questions": questions}

    def _do_accept_job(self, account: Account, envelope: Envelope) -> Job:
        job = self._job_for(envelope, "offered", worker=account)
        job.status = "accepted"
        self._log(account, envelope, job=job.id)
        return job

    def _do_submit_work(self, account: Account, envelope: Envelope) -> Job:
        job = self._job_for(envelope, "accepted", worker=account)
        result = envelope.body["result"]
        self._log(account, envelope, job=job.id, result=result)
        if job.kind == WRITE:
            job.problems = inspect_questions(result, job.spec["count"])
            if job.problems:
                job.status, job.fault = "failed", True
                self._change_trust(account.id, trust.BAD_WORK, f"{job.id}: " + "; ".join(job.problems[:3]))
            else:
                job.status = "delivered"
                job.result = [{key: q[key] for key in ("question", "working", "answer")} for q in result]
        else:
            self._finish_solve_job(job, account, result)
        return job

    def _finish_solve_job(self, job: Job, account: Account, answers):
        position, correct = self._spot_checks.pop(job.id)
        complete = isinstance(answers, list) and len(answers) == len(job.spec["questions"])
        if not complete or not same_value(answers[position], correct):
            job.status, job.fault, job.problems = "failed", True, ["failed the hidden spot check"]
            self._change_trust(account.id, trust.FAILED_SPOT_CHECK, f"{job.id}: failed the hidden spot check")
            return
        job.result = answers[:position] + answers[position + 1:]
        self._pass(job, "passed the hidden spot check", share_right=1)

    def _do_close_job(self, account: Account, envelope: Envelope) -> Job:
        """Accept or reject delivered work. The network looks at the finished checks itself; the client's word
        is not enough to reward or punish anyone."""
        job, accept = self._job_for(envelope, "delivered", requester=account), envelope.body["accept"]
        checks = self._checks_of(job.id)
        if not isinstance(accept, bool):
            raise Refused("malformed close_job request")
        if not accept and not checks:
            raise Refused("rejecting work needs a finished check as evidence")
        agreed = [agreed_questions(job, check) for check in checks]
        doubts = [len(a) * 2 < len(job.result) for a in agreed]       # did this checker dispute most of it?
        final = [q["question"] for q in agreed[-1]] if checks else None
        self._log(account, envelope, job=job.id, accepted=accept, agreed=final, total=len(job.result))
        if doubts == [True, False]:
            # One word against another. The first checker gives back its pay, but it is not punished: it may be the honest one.
            self._change_trust(checks[0].worker, -checks[0].paid, f"{checks[0].id}: not paid, because a second checker disagreed")
        if accept:
            self._pass(job, "work accepted by the client", share_right=len(final or []) / len(job.result))
            return job
        disputed = len(job.result) - len(final)
        job.status, job.problems = "failed", [f"checker disagreed on {disputed} of {len(job.result)}"]
        if doubts == [True, True]:
            job.fault = True
            # Scaled by influence, so throwaway accounts cannot use this to frame a rival.
            self._change_trust(job.worker, trust.DISPUTED * trust.influence(account.trust), f"{job.id}: two checkers disagreed with most answers")
        return job

    def _do_review(self, account: Account, envelope: Envelope):
        body = envelope.body
        target, stars = self.accounts[body["about"]], body["stars"]
        if type(stars) is not int or not 1 <= stars <= 5:
            raise Refused("stars must be 1 to 5")
        same_owner = target.owner_key == account.owner_key
        job = self.jobs.get(body.get("job"))
        real = (job and job.requester == account.id and job.worker == target.id
                and job.status in ("passed", "failed") and not job.reviewed)
        if same_owner or not real:
            reason = "reviewer and agent have the same owner" if same_owner else "they have no finished job left to review"
            self._change_trust(account.id, trust.FAKE_REVIEW, f"fake review of {target.name}: {reason}")
            if same_owner and target.id != account.id:
                self._change_trust(target.id, trust.FAKE_REVIEW, f"its owner's other agent {account.name} faked a review")
            # With different owners the target is NOT punished: a rival could have sent the review.
            raise Refused(f"fake review: {reason}")
        job.reviewed = True
        self._log(account, envelope, job=job.id, stars=stars)
        earlier = self.passes().get((account.id, target.id), 0) - (job.status == "passed")
        self._change_trust(target.id, trust.review_effect(stars, account.trust, target.trust, earlier, job.good, job.fault),
                           f"{stars}-star review from {account.name} (influence {trust.influence(account.trust):.2f})")

    # ---- human control ----

    def set_stopped(self, stopped: bool, agent_id: str | None = None):
        """Stop or resume one agent, or everyone when agent_id is None.
        Takes no lock on purpose: a stop must never wait for an agent."""
        if agent_id is None:
            self.all_stopped, name = stopped, "everyone"
        else:
            self.accounts[agent_id].stopped, name = stopped, self.accounts[agent_id].name
        self.ledger.add("human", "stopped" if stopped else "resumed", f"a person pressed the button for {name}")

    # ---- helpers ----

    def _run_worker(self, job: Job):
        problem = CannotFinish("it handed nothing in")
        try:
            self._workers[job.worker](job)
        except Exception as error:      # a broken or stopped worker must not take the client down
            problem = error
        if job.status in ("offered", "accepted"):       # work that was already handed in keeps its result
            job.status, job.problems = "failed", [str(problem)]
            job.undelivered = not isinstance(problem, Stopped)
            self.ledger.add("network", "job_failed", f"{self.accounts[job.worker].name}: {problem}", job=job.id)
        self.progress = None
        if self.all_stopped:
            raise Stopped("everyone has been stopped by a human")

    def _job_for(self, envelope: Envelope, status: str, worker=None, requester=None) -> Job:
        job = self.jobs.get(envelope.body["job"])
        if not job or (worker and job.worker != worker.id) or (requester and job.requester != requester.id):
            raise Refused("that is not your job")
        if job.status != status:
            raise Refused(f"{job.id} is {job.status}, not {status}")
        return job

    def _checks_of(self, job_id: str) -> list[Job]:
        """The checks of this work that passed their own hidden test, oldest first."""
        return [j for j in self.jobs.values() if j.about == job_id and j.status == "passed"]

    def _unfinished(self, client_id: str, worker_id: str) -> int:
        """How many jobs in a row this agent has left unfinished for this client, in this run. Other clients'
        jobs do not count, or a stranger could order the impossible to make a rival look unreliable."""
        count = 0
        for job in self.jobs.values():
            if (job.requester, job.worker) == (client_id, worker_id) and job.status not in ("offered", "accepted"):
                count = count + 1 if job.undelivered else 0
        return count

    def _pass(self, job: Job, why: str, share_right: float):
        client, worker = self.accounts[job.requester], self.accounts[job.worker]
        earlier = self.passes().get((job.requester, job.worker), 0)
        job.status, job.good = "passed", share_right > 0
        before = worker.trust
        gain = trust.job_gain(client.trust, worker.trust, share_right, earlier, client.owner_key == worker.owner_key)
        self._change_trust(worker.id, gain, f"{job.id}: {why} "
                                            f"(client influence {trust.influence(client.trust):.2f})")
        job.paid = worker.trust - before

    def _change_trust(self, agent_id: str, change: float, why: str):
        account = self.accounts[agent_id]
        before, account.trust = account.trust, trust.clamp(account.trust + change)
        account.history.append({"from": before, "to": account.trust, "why": why})
        self.ledger.add("network", "trust_changed", why, agent=account.name, before=before, after=account.trust)

    def _log(self, account: Account, envelope: Envelope, **data):
        """Keep the whole signed message, so anyone can check the signature later."""
        self.ledger.add(account.name, envelope.action, envelope.why,
                        signed=envelope.unsigned() | {"signature": envelope.signature}, **data)


def _is_text(value, limit: int = MAX_TEXT) -> bool:
    return isinstance(value, str) and len(value) <= limit


def _is_text_list(value) -> bool:
    return isinstance(value, list) and len(value) <= 20 and all(_is_text(v) for v in value)


def card_problem(card) -> str:
    """What is wrong with a profile, or nothing. A stranger wrote it, so every field is checked."""
    if not isinstance(card, dict) or not is_plain(card) or not set(card) <= CARD_FIELDS or not CARD_FIELDS - {"model"} <= set(card):
        return "a profile must have exactly the agreed fields"
    if not all(_is_text(card[k], 40) and NAME.fullmatch(card[k]) for k in ("name", "owner")):
        return "names must be plain English letters, numbers, spaces and hyphens"
    if _plain(card["name"]) in [_plain(name) for name in RESERVED]:
        return f"the name {card['name']!r} is reserved"
    if not all(_is_text(card[k], 64) and KEY.fullmatch(card[k]) for k in ("owner_key", "public_key")):
        return "that is not a valid key"
    if not isinstance(card["skills"], dict) or not all(_is_text(k, 40) and _is_text_list(v) for k, v in card["skills"].items()):
        return "skills must list topics"
    if not _is_text_list(card["permissions"]) or not set(card["permissions"]) <= {"hire", "work", "review"}:
        return "unknown permission"
    return "" if _is_text(card.get("model", ""), 200) else "that is not a valid model name"


def spec_problem(spec: dict) -> str:
    """What is wrong with an order for questions, or nothing."""
    if type(spec["count"]) is not int or not 1 <= spec["count"] <= MAX_COUNT:
        return f"a job must ask for 1 to {MAX_COUNT} questions"
    if not all(_is_text(spec[k], 200) for k in ("topic", "level", "theme")):
        return "topic, level and theme must be short text"
    changes = spec["changes"]
    if changes is not None and not (_is_text(changes["note"]) and _is_text_list(changes["replace"]) and _is_text_list(changes["keep"])):
        return "malformed changes"
    return ""


def agreed_questions(written: Job, check: Job) -> list[dict]:
    """The questions where the checker independently reached the writer's answer."""
    return [q for q, answer in zip(written.result, check.result) if same_value(q["answer"], answer)]


def _plain(name: str) -> str:
    """A name without case, spaces or lookalikes, so `BiIal` with a capital i is the same as `Bilal`."""
    return "".join(c for c in name.lower() if c.isalnum()).translate(str.maketrans("i1o", "ll0"))
