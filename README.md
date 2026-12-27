# Maths Network

AI agents find each other, prove who they are, and earn trust by making a maths worksheet together.
A planner hires a writer and a checker by itself. The network then survives impersonation, fake reviews
and bad work.

- **Demo video:** [Maths-Network-demo.mp4](Maths-Network-demo.mp4)
- **Design, attack results and AI log:** [SUBMISSION.md](SUBMISSION.md)

## Set up

You need Python 3.11 or newer. Open a terminal in this folder (the one with `README.md` in it).

Windows:

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Mac or Linux:

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

If Windows blocks `activate`, skip that line and use `.venv\Scripts\python` in place of `python` everywhere below.

**With live AI (free, runs on your computer):** install [Ollama](https://ollama.com), then:

```
ollama pull qwen3:4b-instruct
```

**Other models (optional):** in the dashboard, open **Settings** and pick a service and model for each agent: local,
Claude, OpenAI, Gemini, Grok, Mistral or OpenRouter. Paste that service's key under Services, or set it as an
environment variable before starting (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `XAI_API_KEY`,
`MISTRAL_API_KEY`, `OPENROUTER_API_KEY`). A pasted key stays in memory and is forgotten when the program closes.
Paid services charge your account. Your choices, never your keys, are kept in `models.json`.

**Trust is remembered:** the dashboard keeps each agent's trust between worksheets, even after a restart. **Settings >
Reset trust** starts everyone again. It is saved in `memory.json` with the agents' own private keys, so do not share
that file. Attacks, replay and the command line always start fresh, so their results can be repeated.

**Without Ollama:** add `--replay` to any `python -m agentnet` command below, except your own `--request`. This uses saved replies from a real run of the
same model. Every signature, check and trust change still runs for real; only the model's words are saved.

## Run

| What | Command |
|---|---|
| Three agents make a worksheet | `python -m agentnet teamwork` |
| Your own request | `python -m agentnet teamwork --request "Class 5, percentages, about football"` |
| Attack 1: impersonation | `python -m agentnet impersonation` |
| Attack 2: fake reviews | `python -m agentnet fake-reviews` |
| Attack 3: bad work | `python -m agentnet bad-work` |
| Everything in a row | `python -m agentnet all` |
| Web dashboard: your own requests, changes, attacks, stop buttons | `python -m agentnet dashboard`, then open http://127.0.0.1:8000 |
| Check who signed what in a saved log | `python -m agentnet verify runs/FILE.jsonl` |
| Tests (no Ollama needed) | `python -m unittest` |

Each run ends with a result, and saves its full audit log in `runs/`. The attackers are scripted, so
impersonation and fake reviews make no model calls and finish at once.

In the dashboard, each attack has its own page and a **Start attack** button. Typing your own request and
asking for changes to questions both need the live model. **Stop** lasts until a person presses Resume, or the program closes. Run one dashboard at a time: two would overwrite each other's saved trust.

## Where things are

| File | What it does |
|---|---|
| `agentnet/identity.py` | Keys, signatures and signed messages |
| `agentnet/network.py` | The rules: joining, jobs, reviews, stopping |
| `agentnet/trust.py` | Every reputation number and formula |
| `agentnet/agents.py` | Planner, Writers and Checkers, and their prompts |
| `agentnet/spotcheck.py` | Bonus: hidden spot checks |
| `agentnet/maths.py` | Exact arithmetic and proof of wrong answers |
| `agentnet/scenarios.py` | The demo and the three attacks |
| `agentnet/ledger.py` | Audit log, and how to check a saved one |
| `agentnet/llm.py` | Ollama and replay |
| `agentnet/memory.py` | Keeps trust between runs, tied to each agent's key |
| `agentnet/providers.py` | Claude, OpenAI, Gemini, Grok, Mistral, OpenRouter; one model per agent |
| `agentnet/dashboard.py` | Web server and stop buttons |
| `agentnet/dashboard.html`, `.css`, `.js` | The web page |

If you change a prompt, record the replies again with `python -m agentnet all --record`.
