"""Keeps the honest agents' identity and trust between runs, until a person presses Reset.

Trust belongs to a key, not a name. So the agent's private key is saved with its trust, and someone who
only copies the name gets nothing. The file stays on this computer and is left out of the repository."""

import json
import math
import time
from pathlib import Path

from .identity import KeyPair
from .trust import clamp

MEMORY_FILE = Path(__file__).parent.parent / "memory.json"
TRIES = 5              # attempts to save
KEEP_HISTORY = 20      # changes shown on a profile


class Memory:
    def __init__(self, path: Path | None = None):
        self._path = path or MEMORY_FILE
        self._saved = self._read()

    def _read(self) -> dict:
        """What was saved, or nothing at all if the file is missing or damaged."""
        try:
            saved = json.loads(self._path.read_text(encoding="utf-8"))
            for agent in saved["agents"].values():
                KeyPair(agent["key"])
                if not math.isfinite(agent["trust"]):
                    raise ValueError("trust must be a number")
                agent["trust"] = clamp(agent["trust"])
                agent["history"] = [{"from": h["from"], "to": h["to"], "why": h["why"]} for h in agent["history"]]
            saved["passes"] = [[str(client), str(worker), int(count)] for client, worker, count in saved["passes"]]
            return saved
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            return {"agents": {}, "passes": []}

    def keys_for(self, name: str) -> KeyPair:
        saved = self._saved["agents"].get(name)
        return KeyPair(saved["key"]) if saved else KeyPair()

    def restore(self, network, agents: list):
        """Give returning agents back their trust, then save every later change as it happens."""
        for agent in agents:
            if saved := self._saved["agents"].get(agent.name):
                network.restore(agent.id, saved["trust"], saved["history"])
        network.past_passes = {(client, worker): count for client, worker, count in self._saved["passes"]}

        def save(entry: dict):
            if entry["action"] == "trust_changed":      # saved at once, so closing the program cannot undo a penalty
                self._save(network, agents)
        network.ledger.listeners.insert(0, save)

    def _save(self, network, agents: list):
        accounts = {agent: network.accounts[agent.id] for agent in agents}
        self._saved = {
            "agents": {agent.name: {"key": agent.keys.private_hex(), "trust": account.trust, "history": account.history[-KEEP_HISTORY:]}
                       for agent, account in accounts.items()},
            "passes": [[client, worker, count] for (client, worker), count in network.passes().items()]}
        draft = self._path.with_suffix(".tmp")      # swapped in whole, so a crash cannot leave half a file
        for _ in range(TRIES):
            try:
                draft.write_text(json.dumps(self._saved, indent=1, ensure_ascii=False), encoding="utf-8")
                draft.replace(self._path)
                return
            except OSError:         # Windows refuses while another program has the file open
                time.sleep(0.1)
        print(f"Could not save trust to {self._path}. Is it open in another program?", flush=True)

    def reset(self):
        self._path.unlink(missing_ok=True)
        self._saved = {"agents": {}, "passes": []}
