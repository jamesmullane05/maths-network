"""Exact arithmetic for checking answers. Never uses eval(): agent output is untrusted."""

import ast
import operator
import re
from fractions import Fraction

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
MAX_LENGTH = 200
MAX_QUESTION = 400
ALLOWED = re.compile(r"[0-9.+*/() -]+")      # no letters, so no names, comments or giant numbers like 1e999999


def evaluate(expression: str) -> Fraction:
    """Evaluate + - * / and brackets exactly. Raises ValueError for anything else."""
    text = str(expression).replace("×", "*").replace("÷", "/").replace("−", "-").strip()
    if len(text) > MAX_LENGTH:
        raise ValueError("expression too long")
    if not ALLOWED.fullmatch(text):
        raise ValueError(f"only + - * / and numbers are allowed, got {text!r}")
    try:
        return _walk(ast.parse(text, mode="eval").body, text)
    except (SyntaxError, ZeroDivisionError, RecursionError) as error:
        raise ValueError(f"cannot evaluate {text!r}") from error


def _walk(node, text) -> Fraction:
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return Fraction(ast.get_source_segment(text, node))
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_walk(node.left, text), _walk(node.right, text))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_walk(node.operand, text)
    raise ValueError(f"only + - * / and numbers are allowed, got {text!r}")


def same_value(a, b) -> bool:
    try:
        return evaluate(a) == evaluate(b)
    except ValueError:
        return False


def for_people(answer: str, topic: str) -> str:
    """Show 99/2 as 49.5, except on a fractions worksheet or when the decimal never ends."""
    value = evaluate(answer)
    decimal = f"{float(value):.6f}".rstrip("0").rstrip(".")
    return decimal if topic != "fractions" and Fraction(decimal) == value else str(value)


def inspect_questions(questions, expected_count: int) -> list[str]:
    """Problems that code can prove, with no opinion involved. Empty list means none found."""
    if not isinstance(questions, list) or len(questions) != expected_count:
        return [f"expected {expected_count} questions"]
    problems, seen = [], set()
    for number, q in enumerate(questions, 1):
        if not isinstance(q, dict) or not all(isinstance(q.get(k), str) for k in ("question", "working", "answer")):
            problems.append(f"Q{number}: missing question, working or answer")
            continue
        key = " ".join(q["question"].lower().split())
        if not key or key in seen or len(key) > MAX_QUESTION:
            problems.append(f"Q{number}: empty, repeated or far too long")
        seen.add(key)
        try:
            correct = evaluate(q["working"])
        except ValueError:
            problems.append(f"Q{number}: working is not valid arithmetic")
            continue
        if not same_value(q["answer"], correct):
            problems.append(f"Q{number}: answer {q['answer']} is wrong, {q['working']} = {correct}")
    return problems
