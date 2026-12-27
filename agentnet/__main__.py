"""Command line: python -m agentnet {teamwork,impersonation,fake-reviews,bad-work,all,dashboard}
or, to check a saved log: python -m agentnet verify runs/FILE.jsonl"""

import argparse
import json
import sys
from pathlib import Path

from .ledger import Ledger, check_file, new_log
from .llm import ModelError, Recorder, Replay
from .network import Refused
from .providers import Team
from .scenarios import SCENARIOS, World

RECORDED_SEED = 7     # replay needs the same spot checks that were recorded; live runs are random


def print_entry(entry: dict):
    data = entry["data"]
    if entry["action"] == "note":
        print(f"\n  >> {data['kind'].replace('_', ' ').upper()}: {entry['why']}")
    elif entry["action"] == "trust_changed":
        print(f"     trust: {data['agent']} {data['before']} -> {data['after']}  ({entry['why']})")
    else:
        print(f"{entry['seq']:>4} {entry['actor']}: {entry['action']} - {entry['why']}")


def print_result(result: dict):
    sheet = result.pop("worksheet", None)
    if sheet:
        print(f"\n--- {sheet['title']} ({sheet['level']}) by {', '.join(sheet['team'])} ---")
        for number, q in enumerate(sheet["questions"], 1):
            print(f"{number}. {q['question']}\n   Answer: {q['answer']}   [{q['working']}]")
    print("\nRESULT", json.dumps(result, indent=2, ensure_ascii=False))


def main() -> int:
    parser = argparse.ArgumentParser(prog="agentnet")
    parser.add_argument("scenario", choices=[*SCENARIOS, "all", "dashboard", "verify"])
    parser.add_argument("log", nargs="?", type=Path, help="for verify: a saved log from the runs folder")
    parser.add_argument("--replay", action="store_true", help="use saved model replies; Ollama not needed")
    parser.add_argument("--record", action="store_true", help="use Ollama and save its replies for --replay")
    parser.add_argument("--request", help="your own worksheet request, for teamwork (needs Ollama)")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    if args.scenario == "verify":
        if not args.log or not args.log.is_file():
            parser.error("verify needs a saved log, such as runs/teamwork-....jsonl")
        report = check_file(args.log)
        print(json.dumps(report, indent=2))
        return 1 if report["problems"] else 0
    if args.replay and args.request:
        parser.error("your own --request needs live AI, so it cannot be used with --replay")

    llm = Replay() if args.replay else Recorder() if args.record else Team()
    seed = RECORDED_SEED if args.replay or args.record else None
    if args.scenario == "dashboard":
        from .dashboard import serve
        serve(llm, seed, args.port)
        return 0

    names = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    ok = True
    for name in names:
        print(f"\n{'=' * 20} {name} | {llm.label} {'=' * 20}")
        path = new_log(name)
        ledger = Ledger(path)
        ledger.listeners.append(print_entry)
        try:
            world = World(llm, ledger, seed)
            custom = [args.request] if args.request and name == "teamwork" else []
            result = SCENARIOS[name](world, *custom)
        except (ModelError, Refused) as error:
            print(f"\nSTOPPED: {error}")
            return 1
        print_result(result)
        print("Audit log intact:", ledger.is_intact(), f"({path.as_posix()})")
        ok = ok and result.get("success", True) and not result.get("attack_succeeded", False)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
