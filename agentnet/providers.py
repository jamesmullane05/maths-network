"""Lets each agent think with a different model: local, Claude, OpenAI, or anything that copies OpenAI's API.

A key comes from an environment variable or the Settings page. One typed into the page is kept in memory only:
it is never saved, logged or sent back to the page, and it is gone when the program closes."""

import http.client
import importlib.util
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from .llm import MODEL, OLLAMA_URL, Busy, ModelError, Ollama, _post

CHOICES_FILE = Path(__file__).parent.parent / "models.json"
AI_AGENTS = ["Priya Planner", "Asha Writer", "Bilal Writer", "Chen Checker", "Dina Checker"]
DEFAULT = {"provider": "ollama", "model": MODEL}
MODEL_NAME = re.compile(r"[\w.:/@-]{1,100}")
CLAUDE_MAX_TOKENS = 16000      # leaves room for thinking as well as the answer

PROVIDERS = {
    "ollama": {"label": "This computer (Ollama)"},
    "claude": {"label": "Claude", "key": "ANTHROPIC_API_KEY", "models": ["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"]},
    # The rest all copy OpenAI's API, so one class can talk to them. "check" is a free page that needs a valid key.
    "openai": {"label": "OpenAI", "key": "OPENAI_API_KEY", "url": "https://api.openai.com/v1", "check": "/models",
               "models": ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna"]},
    "gemini": {"label": "Google Gemini", "key": "GEMINI_API_KEY", "check": "/models",
               "url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "models": ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]},
    "grok": {"label": "Grok (xAI)", "key": "XAI_API_KEY", "url": "https://api.grok.com/v1", "check": "/models",
             "models": ["grok-4.7", "grok-4.6"]},
    "mistral": {"label": "Mistral", "key": "MISTRAL_API_KEY", "url": "https://api.mistral.ai/v1", "check": "/models",
                "models": ["mistral-large-4-0", "mistral-small-latest"]},
    "openrouter": {"label": "OpenRouter", "key": "OPENROUTER_API_KEY", "url": "https://openrouter.ai/api/v1", "check": "/key", "models": []},
}
NOT_FOR_TEXT = ("embed", "image", "audio", "tts", "whisper", "transcribe", "realtime", "moderation", "dall-e", "sora", "video",
                "voice", "ocr", "veo", "imagen", "live")
BUSY = {429, 500, 502, 503, 529}      # worth another try in a few seconds
_typed_keys: dict[str, str] = {}
_found_models: dict[str, list[str]] = {}
_refused: dict[str, str] = {}      # keys from the environment that did not work


class OpenAIStyle:
    """OpenAI, and every service that accepts the same requests."""

    def __init__(self, provider: str, model: str):
        self.provider, self.model, self._about = provider, model, PROVIDERS[provider]
        self.name = f"{model} ({self._about['label']})"

    def ask(self, prompt: str, schema: dict) -> dict:
        label = self._about["label"]
        if not key_for(self.provider):
            raise ModelError(f"{label} needs a key. Add it in Settings")
        rules = {"type": "json_schema", "json_schema": {"name": "reply", "strict": True, "schema": simple_schema(schema)}}
        try:
            try:
                text = self._chat(prompt, {"response_format": rules})
            except urllib.error.HTTPError as error:
                if error.code not in (400, 422) or about_the_key(error):
                    raise
                # Some models cannot be held to a schema. Ask in words instead, and check the reply just the same.
                text = self._chat(f"{prompt}\n\nReply with only JSON that fits this schema, and nothing else:\n"
                                  f"{json.dumps(simple_schema(schema))}", {})
            return checked(text, schema, label)
        except urllib.error.HTTPError as error:
            kind = Busy if error.code in BUSY else ModelError
            raise kind(explain(label, self.model, 401 if about_the_key(error) else error.code)) from None
        except (OSError, http.client.HTTPException) as error:
            raise ModelError(f"cannot reach {label}") from error
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
            raise ModelError(f"{label} did not return a usable answer") from error

    def _chat(self, prompt: str, extra: dict) -> str:
        body = {"model": self.model, "messages": [{"role": "user", "content": prompt}], **extra}
        reply = _post(self._about["url"] + "/chat/completions", body, key_for(self.provider))
        choice = reply["choices"][0]
        if choice["message"].get("refusal") or choice.get("finish_reason") not in ("stop", None):
            raise ModelError(f"{self._about['label']} did not finish its answer")
        content = choice["message"]["content"]
        if isinstance(content, list):       # Mistral's thinking models send their answer in parts
            content = "".join(part["text"] for part in content if part.get("type") == "text")
        return content


class Claude:
    def __init__(self, model: str):
        self.model, self.name = model, f"{model} (Claude)"

    def ask(self, prompt: str, schema: dict) -> dict:
        import anthropic
        if not key_for("claude"):
            raise ModelError("Claude needs a key. Add it in Settings")
        try:
            reply = anthropic.Anthropic(api_key=key_for("claude"), max_retries=0).messages.create(
                model=self.model, max_tokens=CLAUDE_MAX_TOKENS, messages=[{"role": "user", "content": prompt}],
                output_config={"format": {"type": "json_schema", "schema": simple_schema(schema)}})
            if reply.stop_reason != "end_turn":
                raise ModelError(f"Claude did not finish its answer ({reply.stop_reason})")
            return checked(next(b.text for b in reversed(reply.content) if b.type == "text"), schema, "Claude")
        except anthropic.APIStatusError as error:
            kind = Busy if error.status_code in BUSY else ModelError
            raise kind(explain("Claude", self.model, error.status_code)) from None
        except anthropic.APIConnectionError as error:
            raise ModelError("cannot reach Claude") from error
        except (ValueError, StopIteration) as error:
            raise ModelError("Claude did not return a usable answer") from error


def saved_choices() -> dict:
    """The models picked last time. A missing or damaged file means the usual ones."""
    try:
        saved = json.loads(CHOICES_FILE.read_text(encoding="utf-8"))
        return {name: dict(choice) for name, choice in saved.items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


class Team:
    """Remembers which model each agent uses, and connects them."""

    def __init__(self, choices: dict | None = None):
        saved = saved_choices() if choices is None else choices
        saved = {name: c for name, c in saved.items() if name in AI_AGENTS and c.get("provider") in PROVIDERS and c.get("model")}
        self.choices = {name: dict(DEFAULT) for name in AI_AGENTS} | saved

    def for_agent(self, name: str):
        provider, model = self.choices[name]["provider"], self.choices[name]["model"]
        return Ollama(model) if provider == "ollama" else Claude(model) if provider == "claude" else OpenAIStyle(provider, model)

    @property
    def label(self) -> str:
        return "live: " + ", ".join(dict.fromkeys(self.for_agent(name).name for name in AI_AGENTS))

    def warm_up(self):
        for model in {c["model"] for c in self.choices.values() if c["provider"] == "ollama"}:
            Ollama(model).warm_up()

    def choose(self, agent: str, provider: str, model: str):
        """Change one agent's model, once we know it can work. Raises ValueError with a plain reason."""
        if agent not in AI_AGENTS or provider not in PROVIDERS:
            raise ValueError("unknown agent or service")
        if not MODEL_NAME.fullmatch(model):
            raise ValueError("please enter a model name")
        if problem := missing(provider):
            raise ValueError(problem)
        if provider == "ollama" and model not in local_models():
            raise ValueError(f"{model} is not on this computer. Run: ollama pull {model}")
        self.choices[agent] = {"provider": provider, "model": model}
        CHOICES_FILE.write_text(json.dumps(self.choices, indent=1), encoding="utf-8")

    def describe(self) -> dict:
        """What the Settings page shows. It says whether a key exists, never what it is."""
        found = {key: models_for(key) for key in PROVIDERS}     # first, because this is what notices a refused key
        providers = [{"id": key, "label": p["label"], "problem": missing(key) or _refused.get(key, ""), "needs_key": "key" in p,
                      "key_typed_here": key in _typed_keys, "models": found[key]} for key, p in PROVIDERS.items()]
        return {"agents": [{"name": name, **self.choices[name]} for name in AI_AGENTS], "providers": providers}


def missing(provider: str) -> str:
    """What still has to be set up before this service can be used, or nothing."""
    if provider == "ollama":
        return "" if local_models() else "Ollama is not running"
    if provider == "claude" and not importlib.util.find_spec("anthropic"):
        return "Run: pip install anthropic"
    return "" if key_for(provider) else "Needs a key"


def key_for(provider: str) -> str:
    return _typed_keys.get(provider) or os.environ.get(PROVIDERS[provider]["key"], "").strip()


def use_key(provider: str, key: str):
    """Keep a typed key in memory, if the service accepts it. An empty key forgets it. Checking costs nothing."""
    if "key" not in PROVIDERS.get(provider, {}):
        raise ValueError("unknown service")
    _found_models.pop(provider, None)
    _refused.pop(provider, None)
    if not key:
        _typed_keys.pop(provider, None)
        return
    if not re.fullmatch(r"[!-~]{8,400}", key):
        raise ValueError("that does not look like a key")
    _found_models[provider] = list_models(provider, key)        # raises if the key is refused
    _typed_keys[provider] = key


def list_models(provider: str, key: str) -> list[str]:
    """Ask the service which models this key can use. Raises ValueError with a plain reason."""
    about, headers = PROVIDERS[provider], {"Authorization": f"Bearer {key}"}
    if provider == "claude":
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        base = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com") + "/v1"
        pages = ["/models?limit=100"]
    else:
        base, pages = about["url"], list(dict.fromkeys([about["check"], "/models"]))
    try:
        for page in pages:
            with urllib.request.urlopen(urllib.request.Request(base + page, headers=headers), timeout=15) as response:
                found = json.load(response)
        names = [str(m["id"]).removeprefix("models/") for m in found["data"]]
    except urllib.error.HTTPError as error:
        raise ValueError(explain(about["label"], "", 401 if error.code == 400 else error.code)) from None
    except (OSError, http.client.HTTPException):
        raise ValueError(f"cannot reach {about['label']}") from None
    except (ValueError, KeyError, TypeError):
        return []       # the key works, but the list is unreadable: fall back to our own suggestions
    return [n for n in names if MODEL_NAME.fullmatch(n) and not any(word in n.lower() for word in NOT_FOR_TEXT)]


def models_for(provider: str) -> list[str]:
    """Suggested models first, then everything else this key can use."""
    if provider == "ollama":
        return local_models()
    suggested = PROVIDERS[provider]["models"]
    if provider not in _found_models and key_for(provider):
        try:
            _found_models[provider] = list_models(provider, key_for(provider))
        except ValueError as error:
            _refused[provider] = str(error)
            return suggested
    found = _found_models.get(provider)
    return [m for m in suggested if m in found] + sorted(set(found) - set(suggested)) if found else suggested


def local_models() -> list[str]:
    try:
        with urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=3) as response:
            found = json.load(response)["models"]
    except (OSError, http.client.HTTPException, ValueError, KeyError):
        return []
    return [m["name"] for m in found if "bert" not in (m.get("details") or {}).get("family", "")]     # bert models cannot chat


def simple_schema(schema):
    """Drop the limits some services reject. The agents check every reply themselves anyway."""
    if isinstance(schema, list):
        return [simple_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    if "properties" in schema:
        return {"type": "object", "properties": {k: simple_schema(v) for k, v in schema["properties"].items()},
                "required": schema["required"], "additionalProperties": False}
    return {k: simple_schema(v) for k, v in schema.items() if k not in ("pattern", "maxLength", "minItems", "maxItems")}


def checked(text: str, schema: dict, label: str) -> dict:
    """Read the JSON in a reply and make sure it has the shape we asked for."""
    reply = json.loads(text[text.index("{"):text.rindex("}") + 1])
    if not fits(reply, schema):
        raise ModelError(f"{label} did not return a usable answer")
    return reply


def fits(value, schema: dict) -> bool:
    kind = schema["type"]
    if kind == "object":
        return isinstance(value, dict) and all(k in value and fits(value[k], v) for k, v in schema["properties"].items())
    if kind == "array":
        return isinstance(value, list) and all(fits(item, schema["items"]) for item in value)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, str) and value in schema.get("enum", [value])


def about_the_key(error: urllib.error.HTTPError) -> bool:
    """Grok and Gemini answer a wrong key with 400, which otherwise means a bad request."""
    if not hasattr(error, "said"):
        error.said = error.read(2000).decode(errors="replace").lower()      # can only be read once
    return error.code == 401 or (error.code == 400 and "api key" in error.said)


def explain(label: str, model: str, code: int) -> str:
    reasons = {401: "refused the key", 403: "refused the key", 402: "says the credit has run out", 404: f"does not know the model {model}",
               429: "says the limit or credit has run out"}
    return f"{label} {reasons.get(code, f'returned error {code}')}"
