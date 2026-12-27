"""Append-only record of what happened and why. Each entry includes the hash of the one before,
so editing or removing an old entry breaks every hash after it. Someone who rewrites every hash still cannot
fake an agent's signature. Cutting entries off the end is only visible if you noted the last hash."""

import hashlib
import json
import threading
import time
from pathlib import Path

from .identity import Envelope, canonical, id_from_key, verify

RUNS = Path("runs")


class Ledger:
    def __init__(self, path: Path | None = None):
        self.entries: list[dict] = []
        self.listeners = []
        self._path = path
        self._lock = threading.Lock()
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")

    def add(self, actor: str, action: str, why: str, **data) -> dict:
        with self._lock:
            entry = {
                "seq": len(self.entries) + 1,
                "time": time.strftime("%H:%M:%S"),
                "actor": actor,
                "action": action,
                "why": why,
                "data": data,
                "prev": self.entries[-1]["hash"] if self.entries else "start",
            }
            entry["hash"] = self._hash(entry)
            self.entries.append(entry)
            if self._path:
                with self._path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        for listener in self.listeners:
            listener(entry)
        return entry

    def is_intact(self) -> bool:
        prev = "start"
        for entry in self.entries:
            body = {k: v for k, v in entry.items() if k != "hash"}
            if entry["prev"] != prev or entry["hash"] != self._hash(body):
                return False
            prev = entry["hash"]
        return True

    @staticmethod
    def _hash(body: dict) -> str:
        return hashlib.sha256(canonical(body)).hexdigest()


def new_log(name: str, folder: Path = RUNS) -> Path:
    """A file name of its own for each run, so an old log is never overwritten."""
    return folder / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1000000:06}.jsonl"


def check_file(path: Path) -> dict:
    """Read a saved log and check it again from nothing: every hash, and every agent's signature.
    The network's own entries, such as trust changes, are covered by the hashes only."""
    log, members, problems, signed = Ledger(), {}, [], 0
    try:
        log.entries = [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]
        if not log.is_intact():
            problems.append("an entry was edited or removed")
        for entry in log.entries:
            signed += "signed" in entry["data"]
            if problem := _signature_problem(entry, members):
                problems.append(f"entry {entry['seq']}: {problem}")
    except (ValueError, KeyError, TypeError, AttributeError):
        problems.append("part of the file cannot be read")
    return {"entries": len(log.entries), "signed_actions": signed, "problems": problems,
            "last_hash": log.entries[-1]["hash"] if log.entries and not problems else ""}


def _signature_problem(entry: dict, members: dict[str, dict]) -> str:
    """What is wrong with one entry, or nothing. `members` maps each agent's ID to its profile."""
    data = entry["data"]
    if entry["action"] == "joined":
        card = data["card"]
        if data["id"] != id_from_key(card["public_key"]) or data["id"] in members:
            return "this ID does not belong to that key"
        if entry["actor"] != card["name"] or not verify(card["public_key"], card, data["signature"]):
            return "the profile was not signed by its agent"
        members[data["id"]] = card
    elif "signed" in data:
        message = Envelope(**data["signed"])
        card = members.get(message.sender)
        if (not card or (entry["actor"], entry["action"], entry["why"]) != (card["name"], message.action, message.why)
                or ("result" in data and data["result"] != message.body.get("result"))
                or not verify(card["public_key"], message.unsigned(), message.signature)):
            return f"not what {entry['actor']} signed"
    return ""
