"""Human control: a local web page showing profiles, actions and reasons, with stop buttons."""

import json
import os
import threading
import traceback
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .ledger import RUNS, Ledger, new_log
from .llm import ModelError, Replay
from .memory import Memory
from .network import Refused
from .providers import Team, use_key
from .scenarios import REQUEST, SCENARIOS, World, change_questions

HERE = Path(__file__).parent
FILES = {"/": ("dashboard.html", "text/html"), "/dashboard.css": ("dashboard.css", "text/css"),
         "/dashboard.js": ("dashboard.js", "text/javascript")}
MAX_BODY = 10_000      # bytes in one request from the page
HOLD = 2.5             # seconds each key moment stays on screen
BIG_TRUST_LOSS = 5
MAX_REQUEST = 150
ANY_CHANGE = "Write something different."
UNEXPECTED = "Something unexpected went wrong. The details are in the window where you started the program."


def is_key_moment(entry: dict, makes_worksheet: bool) -> bool:
    """The few steps worth showing one at a time. Everything else is still in the full record."""
    if entry["action"] == "note":
        return entry["data"]["kind"] != "got_through"      # the note after it explains what that meant
    if entry["action"] == "trust_changed":
        return entry["data"]["before"] - entry["data"]["after"] >= BIG_TRUST_LOSS
    return makes_worksheet and entry["action"] in ("planned", "post_job", "accept_job", "close_job", "asked_for_changes")


class Control:
    """Holds the current run. Only one scenario runs at a time.
    Each run is a new network, so this is also what remembers who a person has stopped."""

    def __init__(self, llm, seed, memory: Memory | None = None, runs: Path = RUNS):
        self.llm, self.seed, self.memory, self.runs = llm, seed, memory, runs
        self.all_stopped, self.stopped = False, set()       # names of the agents a person has stopped
        self._switch = threading.Lock()      # held while a run starts or a stop is set, so neither can miss the other
        self._thread = None
        self._wake = threading.Event()
        self._new_world("idle")

    def _new_world(self, name: str):
        self.scenario, self.result = name, None
        self.moment = None       # the key moment on screen now
        memory = self.memory if name in ("idle", "teamwork") else None      # attacks never touch real trust
        ledger = Ledger(new_log(f"dashboard-{name}", self.runs) if name != "idle" else None)
        self.world = World(self.llm, ledger, self.seed, memory)
        self.world.network.all_stopped = self.all_stopped
        for account in self.world.network.accounts.values():
            account.stopped = account.name in self.stopped
        if memory:
            self.remembered = self.world.network
        self.world.network.ledger.listeners += [self._keep_stopped, self._hold]

    def _keep_stopped(self, entry: dict):
        """Attackers join after the run starts. If a person stopped one before, it joins stopped."""
        if entry["action"] == "joined" and entry["actor"] in self.stopped:
            self.world.network.accounts[entry["data"]["id"]].stopped = True

    def _hold(self, entry: dict):
        """Pause the run on each key moment so people can follow. A stop button ends the pause."""
        makes_worksheet = self.scenario in ("teamwork", "bad-work")
        if threading.current_thread() is self._thread and is_key_moment(entry, makes_worksheet):
            self.moment = entry
            if not self.world.network.all_stopped:
                self._wake.wait(HOLD)
                self._wake.clear()

    def set_stopped(self, stopped: bool, agent_id: str | None):
        """Stop or resume one agent, or everyone. It lasts until a person resumes them, even in later runs."""
        with self._switch:
            self.world.network.set_stopped(stopped, agent_id)
            if agent_id is None:
                self.all_stopped = stopped
            else:
                name = self.world.network.accounts[agent_id].name
                self.stopped.add(name) if stopped else self.stopped.discard(name)
        self._wake.set()

    def _refuse_if_stopped(self):
        if self.all_stopped:
            raise Refused("everyone is stopped. Press Resume everyone first")

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, name: str, request: str = REQUEST):
        request = " ".join(request.split())
        if not request or len(request) > MAX_REQUEST:
            raise Refused(f"please type a request of up to {MAX_REQUEST} letters")
        if request != REQUEST and isinstance(self.llm, Replay):
            raise Refused("typing your own request needs the live model; this is a replay")
        with self._switch:
            self._refuse_if_stopped()
            if self.running:
                raise Refused("a scenario is already running; stop it or wait")
            self._new_world(name)
            self._wake.clear()
            self._thread = threading.Thread(target=self._run, args=(name, request), daemon=True)
            self._thread.start()

    def reset_trust(self):
        """Forget everything the agents have earned or lost. They start again as new agents."""
        with self._switch:
            if self.running:
                raise Refused("wait for the agents to finish, or stop them first")
            if not self.memory:
                raise Refused("trust is not saved in replay mode")
            self.memory.reset()
            self._new_world("idle")

    def saved_trust(self) -> list[dict]:
        return [{"name": a.name, "trust": a.trust} for a in list(self.remembered.accounts.values())] if self.memory else []

    def change(self, numbers: list[int], note: str):
        """Send questions back to the same agents, on the same network, with a person's comment."""
        note = " ".join(note.split()) or ANY_CHANGE
        if len(note) > MAX_REQUEST:
            raise Refused(f"please keep the comment to {MAX_REQUEST} letters")
        if isinstance(self.llm, Replay):
            raise Refused("asking for changes needs the live model; this is a replay")
        with self._switch:
            self._refuse_if_stopped()
            sheet = (self.result or {}).get("worksheet")
            if self.running or self.scenario != "teamwork" or not sheet:
                raise Refused("there is no finished worksheet to change")
            if not numbers or not set(numbers) <= set(range(1, len(sheet["questions"]) + 1)):
                raise Refused("please choose questions from this worksheet")
            self._wake.clear()
            self._thread = threading.Thread(target=self._run_change, args=(sheet, sorted(set(numbers)), note), daemon=True)
            self._thread.start()

    def _run_change(self, sheet: dict, numbers: list[int], note: str):
        try:
            self.result = change_questions(self.world, sheet, numbers, note)
        except (Refused, ModelError) as error:
            self.result = {"worksheet": sheet, "success": True, "changed": [], "change_failed": f"{error}."}
        except Exception:
            traceback.print_exc()
            self.result = {"worksheet": sheet, "success": True, "changed": [], "change_failed": UNEXPECTED}

    def _run(self, name: str, request: str):
        try:
            custom = [request] if name == "teamwork" else []
            self.result = SCENARIOS[name](self.world, *custom)
        except (Refused, ModelError) as error:
            self.result = {"stopped": str(error)}
        except Exception:       # a bug must never leave the page waiting with no explanation
            traceback.print_exc()
            self.result = {"stopped": UNEXPECTED}

    def state(self) -> dict:
        net = self.world.network
        return {
            "mode": self.llm.label, "live": not isinstance(self.llm, Replay), "scenario": self.scenario, "running": self.running, "moment": self.moment,
            "progress": net.progress,
            "all_stopped": net.all_stopped, "result": self.result, "intact": net.ledger.is_intact(),
            "agents": [asdict(a) for a in list(net.accounts.values())],
            "log": list(net.ledger.entries),
        }


def make_handler(control: Control, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.headers.get("Host") not in allowed_hosts:
                self._reply(403, b"forbidden", "text/plain")
            elif self.path in FILES:
                name, kind = FILES[self.path]
                self._reply(200, (HERE / name).read_bytes(), f"{kind}; charset=utf-8")
            elif self.path == "/trust":
                self._json(200, control.saved_trust())
            elif self.path == "/state":
                self._json(200, control.state())
            elif self.path == "/models" and isinstance(control.llm, Team):
                self._json(200, control.llm.describe())
            else:
                self._reply(404, b"not found", "text/plain")

        def do_POST(self):
            # Other websites cannot send this header, so they cannot press the buttons.
            if self.headers.get("Host") not in allowed_hosts or self.headers.get("X-Agentnet") != "1":
                return self._json(403, {"error": "forbidden"})
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= MAX_BODY:
                    return self._json(400, {"error": "bad request"})
                body = json.loads(self.rfile.read(size))
                if self.path == "/run" and body["scenario"] in SCENARIOS:
                    control.start(body["scenario"], str(body.get("request", REQUEST)))
                elif self.path == "/change":
                    control.change([int(n) for n in body["questions"]], str(body.get("note", "")))
                elif self.path == "/models" and isinstance(control.llm, Team):
                    try:
                        control.llm.choose(body["agent"], body["provider"], str(body["model"]).strip())
                    except ValueError as error:
                        return self._json(409, {"error": str(error)})
                elif self.path == "/key" and isinstance(control.llm, Team):
                    try:
                        use_key(body["provider"], str(body["key"]).strip())
                    except ValueError as error:
                        return self._json(409, {"error": str(error)})
                elif self.path == "/reset":
                    control.reset_trust()
                elif self.path == "/stop":
                    if not isinstance(body["stopped"], bool):
                        raise ValueError("stopped must be true or false")
                    control.set_stopped(body["stopped"], body.get("agent"))
                else:
                    return self._json(404, {"error": "not found"})
                self._json(200, {"ok": True})
            except Refused as error:
                self._json(409, {"error": str(error)})
            except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
                self._json(400, {"error": "bad request"})

        def _json(self, status, data):
            self._reply(status, json.dumps(data).encode(), "application/json")

        def _reply(self, status, content, kind):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")      # so no other site can hide our buttons inside its page
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'")
            try:
                self.end_headers()
                self.wfile.write(content)
            except ConnectionError:
                pass        # the page was closed or reloaded before it got its answer

        def log_message(self, *args):
            pass

    return Handler


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"       # on Windows this would let two dashboards share one port


def serve(llm, seed, port: int):
    if isinstance(llm, Team):
        threading.Thread(target=llm.warm_up, daemon=True).start()
    memory = Memory() if isinstance(llm, Team) else None       # replay must match its recording
    try:
        server = Server(("127.0.0.1", port), make_handler(Control(llm, seed, memory), port))
    except OSError:
        raise SystemExit(f"Port {port} is already in use. Close the other dashboard first, or if it is a different program add --port {port + 1}") from None
    print(f"Dashboard: http://127.0.0.1:{port}  ({llm.label}). Press Ctrl+C to quit.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
