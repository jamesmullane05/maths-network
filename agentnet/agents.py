"""The honest agents: Planner, Writer and Checker. Each has its own keys and its own prompts."""

import time

from .identity import KeyPair, seal
from .llm import Busy
from .maths import evaluate, for_people, inspect_questions
from .network import SOLVE, WRITE, CannotFinish, Job, Network, agreed_questions

TOPICS = ["fractions", "percentages", "ratio", "area", "money"]
TOPIC_MATCH, TOPIC_MISMATCH = 1.0, 0.2      # low enough that a specialist newcomer still gets a chance
UNFINISHED = 0.1        # each job in a row that an agent took but never handed in cuts its score to a tenth
SPARE_QUESTIONS = 2
WAITS = (2, 6)          # seconds to wait before asking a busy service again
MAX_WRITERS = 3
MIN_QUESTIONS, USUAL_QUESTIONS, MAX_QUESTIONS = 3, 4, 6
OTHER = "something else"
NOT_ENOUGH = "Not enough questions passed the checks. Nothing unchecked is ever handed over."
NO_CHECKER = "No checker is free. They may be stopped, or have lost too much trust."
# The model is only able to write arithmetic here: no words, units or % signs. Spaces are allowed
# only around operators, so "10 0" is impossible.
WORKING = {"type": "string", "pattern": "^[0-9(]([0-9.()]| ?[+*/-] ?){0,40}$"}


class Agent:
    def __init__(self, network: Network, name: str, owner: str, owner_keys: KeyPair,
                 skills: dict, permissions: list[str], llm=None, keys: KeyPair | None = None):
        self.llm = llm
        self.name, self.owner, self.network = name, owner, network
        self.keys = keys or KeyPair()
        card = {"name": name, "owner": owner, "owner_key": owner_keys.public,
                "public_key": self.keys.public, "skills": skills, "permissions": permissions,
                "model": llm.name if llm else "None: it follows a script"}
        self.id = network.register(card, self.keys.sign(card), owner_keys.sign(card))
        self.session = network.connect(self.id, self.keys.sign, self.on_job)

    def do(self, action: str, why: str, **body):
        return self.session.send(seal(self.keys, self.id, action, body, why))

    def think(self, prompt: str, schema: dict) -> dict:
        """Ask this agent's model. A human stop is checked before every try, including repeats."""
        for wait in (*WAITS, None):
            self.network.ensure_running(self.id)
            try:
                return self.llm.ask(prompt, schema)
            except Busy:
                if wait is None:
                    raise
                time.sleep(wait)

    @property
    def trust(self) -> float:
        return self.network.accounts[self.id].trust

    def on_job(self, job: Job):
        self.do("accept_job", f"{job.kind} is one of my skills", job=job.id)
        self.do("submit_work", "finished the job", job=job.id, result=self.work(job))

    def work(self, job: Job) -> list:
        raise NotImplementedError


class Planner(Agent):
    """Turns a person's request into a plan, finds partners, and assembles the final worksheet."""

    def __init__(self, network, name, owner, owner_keys, llm, keys=None):
        super().__init__(network, name, owner, owner_keys, {"plan-worksheet": TOPICS}, ["hire", "review"], llm, keys)
        self.why_not = ""       # why the last worksheet could not be made

    def make_worksheet(self, request: str) -> dict | None:
        plan = self.plan(request)
        if not plan["suitable"]:
            return None
        found = self._get_questions(plan, plan["count"])
        if not found:
            return None
        return {**{k: plan[k] for k in ("title", "topic", "level", "theme")}, "questions": found["questions"],
                "team": [self.name, found["writer"], found["checker"]]}

    def change_questions(self, sheet: dict, numbers: list[int], note: str) -> dict | None:
        """Replace the numbered questions after a person's review. The new ones are checked like any others."""
        self.network.ledger.add("human", "asked_for_changes", note, questions=numbers)
        old = [sheet["questions"][n - 1]["question"] for n in numbers]
        kept = [q["question"] for n, q in enumerate(sheet["questions"], 1) if n not in numbers]
        found = self._get_questions(sheet | {"changes": {"note": note, "replace": old, "keep": kept}}, len(numbers))
        if not found:
            return None
        questions = list(sheet["questions"])
        for number, question in zip(numbers, found["questions"]):
            questions[number - 1] = question
        team = list(dict.fromkeys([*sheet["team"], found["writer"], found["checker"]]))
        return sheet | {"questions": questions, "team": team}

    def _get_questions(self, plan: dict, need: int) -> dict | None:
        """Hire a writer, have the work checked, and try another writer if too few questions pass."""
        self.why_not = NOT_ENOUGH
        already = (plan.get("changes") or {"replace": [], "keep": []})
        already = {*already["replace"], *already["keep"]}
        tried = []
        for _ in range(MAX_WRITERS):
            writer = self.choose_partner(WRITE, plan["topic"], avoid_ids=tried)
            if not writer:
                break
            tried.append(writer["id"])
            spec = {k: plan[k] for k in ("topic", "level", "theme")} | {"count": need + SPARE_QUESTIONS,
                                                                        "changes": plan.get("changes")}
            written = self.do("post_job", writer["reason"], kind=WRITE, worker=writer["id"], spec=spec)
            if written.undelivered:
                self.why_not = f"{writer['name']}: {written.problems[0]}."
            if written.status != "delivered":
                continue
            self.why_not = NOT_ENOUGH
            check = self.get_checked(written, [self.owner, writer["owner"]])
            if not check:
                self.why_not = self.why_not if self.why_not != NOT_ENOUGH else NO_CHECKER
                break
            agreed = agreed_questions(written, check)
            if len(agreed) * 2 < len(written.result):
                # Someone is badly wrong: the writer or the checker. Ask somebody else before blaming either.
                second = self.get_checked(written, [self.owner, writer["owner"], self.network.accounts[check.worker].owner])
                if second:
                    check, agreed = second, agreed_questions(written, second)
            good = [q for q in agreed if q["question"] not in already]
            enough = len(good) >= need
            self.do("close_job", f"the checker independently agreed with {len(agreed)} of {len(written.result)} answers; "
                                 f"I need {need}", job=written.id, accept=enough)
            self.review(written, 5 if len(agreed) == len(written.result) else 4 if enough else 2)
            if enough:
                self.review(check, 5)
                return {"questions": [q | {"answer": for_people(q["answer"], plan["topic"])} for q in good[:need]],
                        "writer": writer["name"], "checker": self.network.accounts[check.worker].name}
        return None

    def plan(self, request: str) -> dict:
        """Two small questions work far better than one big one with a small model."""
        topic = self._find_topic(request)
        if topic == OTHER:
            self.network.ledger.add(self.name, "declined", f"the teacher asked: {request}", request=request)
            return {"suitable": False}
        text = {"type": "string"}
        details = self.think(
            f"A teacher asks: {request!r}\n"
            f"Plan a maths worksheet about {topic}. Give 'asked_for', the number of questions the teacher asked for "
            "(0 if they did not say); the school level in the teacher's own words; a short everyday theme for the "
            "word problems, using the teacher's theme if they gave one; and a title.",
            _object(asked_for={"type": "integer"}, level=text, theme=text, title=text))
        asked = details.pop("asked_for")
        details = {key: value[:100] for key, value in details.items()}
        count = max(MIN_QUESTIONS, min(MAX_QUESTIONS, asked)) if asked > 0 else USUAL_QUESTIONS
        plan = {"suitable": True, "topic": topic, "count": count, "asked_for": asked, **details}
        self.network.ledger.add(self.name, "planned", f"the teacher asked: {request}", plan=plan, request=request)
        return plan

    def _find_topic(self, request: str) -> str:
        prompt = ("Sort this request into one group.\n"
                  "- fractions\n- percentages (including discounts and interest)\n- ratio (including proportion and "
                  "mixing)\n- area (of shapes)\n- money (prices, change and budgets)\n"
                  f"- {OTHER}: any other maths topic such as algebra, any other school subject, anything that is "
                  "not a worksheet, or text that makes no sense\n\n"
                  f"Request: {request!r}")
        return self.think(prompt, _object(group={"type": "string", "enum": [*TOPICS, OTHER]}))["group"]

    def choose_partner(self, skill: str, topic: str, avoid_ids=(), avoid_owners=()) -> dict | None:
        """Pick the best candidate: how well it fits the topic, multiplied by how far it is trusted.
        An agent that keeps taking jobs without finishing them drops down the list."""
        found = self.do("search", f"I need someone who can {skill} about {topic}", skill=skill)
        ranked = []
        for c in found:
            if c["id"] in avoid_ids or c["owner"] in avoid_owners:
                continue
            fit = TOPIC_MATCH if topic in c["topics"] else TOPIC_MISMATCH
            ranked.append(c | {"score": round(fit * c["trust"] * UNFINISHED ** c["unfinished"], 1), "fit": fit})
        if not ranked:
            return None
        ranked.sort(key=lambda c: -c["score"])
        best = ranked[0]
        others = ", ".join(f"{c['name']} {c['score']}" for c in ranked[1:]) or "nobody else"
        doubt = f" x {UNFINISHED ** best['unfinished']:g} for unfinished jobs" if best["unfinished"] else ""
        best["reason"] = (f"chose {best['name']}: topic fit {best['fit']} x trust {best['trust']}{doubt} = "
                          f"{best['score']} (others: {others})")
        return best

    def get_checked(self, written: Job, avoid_owners: list[str]) -> Job | None:
        """Hire a checker who shares no owner with these. If one fails its spot check, try another."""
        tried = []
        while checker := self.choose_partner(SOLVE, written.spec["topic"], tried, avoid_owners):
            tried.append(checker["id"])
            check = self.do("post_job", checker["reason"], kind=SOLVE, worker=checker["id"], about=written.id)
            if check.status == "passed":
                return check
            if check.undelivered:
                self.why_not = f"{checker['name']}: {check.problems[0]}."
        return None

    def review(self, job: Job, stars: int):
        self.do("review", f"{job.id} is finished and this is my honest rating", about=job.worker, job=job.id, stars=stars)


class Writer(Agent):
    """Writes word problems. The model writes the words and the working; code does the arithmetic."""

    def __init__(self, network, name, owner, owner_keys, llm, topics, keys=None):
        super().__init__(network, name, owner, owner_keys, {WRITE: topics}, ["work"], llm, keys)

    def work(self, job: Job) -> list:
        spec, questions = job.spec, []
        for attempt in range(1, 4):
            missing = spec["count"] - len(questions)
            if not missing:
                break
            avoid = "".join(f"\n- {q['question']}" for q in questions)
            theme = spec["theme"]
            if spec["changes"]:     # the old theme must not outvote what the teacher now asks for
                theme = f"{theme}, unless the teacher's comment below names a different theme; then use only that one"
            prompt = (f"Write {missing} different maths word problems about {spec['topic']} for {spec['level']} "
                      f"students. Theme: {theme}. Attempt {attempt}.\n"
                      "Each must have exactly one numerical answer and contain every number needed to solve it. "
                      "State clearly what the answer should be measured in, and use that same unit in the working "
                      "(for example pounds, not pence).\n"
                      "'working' is the arithmetic that gives the answer, using only numbers, + - * / and "
                      "brackets, for example (3/4) * 20. No words, units, % or = signs.\n"
                      "If a question asks how many whole things there are, such as people, cakes or tins, choose "
                      "numbers so that the answer is a whole number."
                      + self._changes_wanted(spec["changes"])
                      + (f"\nDo not repeat these:{avoid}" if avoid else ""))
            reply = self.think(prompt, _object(questions=_list(_object(
                question={"type": "string", "maxLength": 300}, working=WORKING), missing)))
            questions += self._usable(reply["questions"], questions, spec["topic"])[:missing]
        if len(questions) < spec["count"]:
            # Say so honestly. Handing in too little as if it were finished would be bad work.
            raise CannotFinish(f"could only write {len(questions)} of {spec['count']} good questions")
        return questions

    @staticmethod
    def _changes_wanted(changes: dict | None) -> str:
        if not changes:
            return ""
        return ("\nThe teacher reviewed these questions and wants them replaced:\n- " + "\n- ".join(changes["replace"])
                + f"\nThe teacher's comment: {changes['note']!r}. Every new question must follow this comment."
                + ("\nThe worksheet already has these, so do not repeat them:\n- " + "\n- ".join(changes["keep"])
                   if changes["keep"] else ""))

    @staticmethod
    def _usable(drafts: list[dict], existing: list[dict], topic: str) -> list[dict]:
        """Work out each answer exactly, and drop drafts that are broken or repeated."""
        good = []
        for draft in drafts:
            try:
                answer = evaluate(draft["working"])
            except ValueError:
                continue
            if topic == "money" and answer * 100 % 1:
                continue        # nobody can pay 2/3 of a pound
            finished = {**draft, "answer": str(answer)}
            together = existing + good + [finished]
            if answer > 0 and not inspect_questions(together, len(together)):
                good.append(finished)
        return good


class Checker(Agent):
    """Solves each question from its words alone, without seeing the writer's working or answer."""

    def __init__(self, network, name, owner, owner_keys, llm, topics, keys=None):
        super().__init__(network, name, owner, owner_keys, {SOLVE: topics}, ["work"], llm, keys)

    def work(self, job: Job) -> list:
        questions, answers = job.spec["questions"], []
        for question in questions:
            self.network.report_progress(self.id, len(answers), len(questions))
            answers.append(self._solve(question))
        self.network.report_progress(self.id, len(answers), len(questions))
        return answers

    def _solve(self, question: str) -> str | None:
        prompt = (f"Solve this maths problem:\n{question}\n\n"
                  "First say in one short sentence what to do. Then give 'working': the whole calculation as one "
                  "arithmetic expression, starting from the numbers in the question. Examples: a $40 item with 10% "
                  "off costs 40 * (1 - 10/100). 3 items at $4 paid with $20 leave 20 - 3 * 4. Use only numbers, "
                  "+ - * / and brackets.")
        reply = self.think(prompt, _object(plan={"type": "string", "maxLength": 200}, working=WORKING))
        try:
            return str(evaluate(reply["working"]))
        except ValueError:
            return None     # counts as "could not confirm", never as agreement


def _object(**properties) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties)}


def _list(item: dict, count: int) -> dict:
    return {"type": "array", "items": item, "minItems": count, "maxItems": count}
