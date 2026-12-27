"""Where agents get their thinking from: a live Ollama model, or saved replies from a real run."""

import copy
import hashlib
import http.client
import json
import os
import urllib.request
from pathlib import Path

MODEL = os.environ.get("AGENTNET_MODEL", "qwen3:4b-instruct")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
REPLAY_FILE = Path(__file__).parent.parent / "fixtures" / "replay.json"
MAX_TOKENS = 1500        # stops a small model that starts rambling
KEEP_LOADED = "30m"     # keep the model in memory between runs


class ModelError(Exception):
    """The model could not answer. The message says why."""


class Busy(ModelError):
    """An online service is overloaded. Worth another try in a few seconds."""


class Ollama:
    """A free model running on this computer."""

    def __init__(self, model: str = MODEL):
        self.model, self.name = model, f"{model} (this computer)"
        self.label = f"live model {model}"

    def warm_up(self):
        """Load the model into memory early, so the first request is not slow."""
        try:
            _post(OLLAMA_URL + "/api/generate", {"model": self.model, "keep_alive": KEEP_LOADED})
        except (OSError, http.client.HTTPException, ValueError):
            pass        # the first real request will explain what is wrong

    def ask(self, prompt: str, schema: dict) -> dict:
        """Ask for JSON matching `schema`. Temperature 0 keeps answers steady between runs."""
        try:
            reply = _post(OLLAMA_URL + "/api/chat", {
                "model": self.model, "stream": False, "format": schema, "keep_alive": KEEP_LOADED,
                "options": {"temperature": 0, "seed": 1, "num_predict": MAX_TOKENS},
                "messages": [{"role": "user", "content": prompt}]})
            return json.loads(reply["message"]["content"])
        except (OSError, http.client.HTTPException) as error:
            raise ModelError(f"cannot reach Ollama ({error}). Start it and run `ollama pull {self.model}`, "
                             "or use --replay") from error
        except (ValueError, KeyError) as error:
            raise ModelError("the model did not return valid JSON") from error


class Recorder:
    """Uses the live model and saves each reply for Replay."""

    label = f"recording {MODEL}"
    name = f"{MODEL} (this computer)"

    def __init__(self):
        self._live = Ollama()

    def ask(self, prompt: str, schema: dict) -> dict:
        reply = self._live.ask(prompt, schema)
        saved = json.loads(REPLAY_FILE.read_text(encoding="utf-8")) if REPLAY_FILE.exists() else {}
        saved[_key(prompt)] = {"model": MODEL, "prompt": prompt, "reply": reply}
        REPLAY_FILE.write_text(json.dumps(saved, indent=1, ensure_ascii=False), encoding="utf-8")
        return reply


class Replay:
    """Returns saved replies for prompts seen before. It never makes anything up."""

    label = "REPLAY of saved model replies (no live AI)"
    name = f"{MODEL} (saved replies)"

    def __init__(self):
        self._saved = json.loads(REPLAY_FILE.read_text(encoding="utf-8"))

    def ask(self, prompt: str, schema: dict) -> dict:
        try:
            return copy.deepcopy(self._saved[_key(prompt)]["reply"])     # a copy, so nobody can alter the original
        except KeyError:
            raise ModelError("no saved reply for this prompt. Replay only covers the built-in "
                             "scenarios; use Ollama for new requests") from None


def _post(url: str, body: dict, key: str = "") -> dict:
    headers = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {key}"} if key else {})
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(request, timeout=300) as response:
        return json.load(response)


def _key(prompt: str) -> str:
    return hashlib.sha256(prompt.encode()).hexdigest()[:16]
