"""Audit A06 (ADR 0057): a fixed code is raised after the handler that saw the failure, never
inside it. `raise X from None` hides the original exception from the display only: it stays in
`__context__`, with its path, stderr or bytes. A bare `raise` re-raises the original object and
adds nothing, so it is allowed.

The same walk guards the answer channel (ADR 0052, O7): `input(` and `sys.stdin` appear only where
the owner's terminal is read."""

import ast
from pathlib import Path

import pytest

from specwalk.paths import REPO_ROOT

SRC = REPO_ROOT / "src" / "specwalk"
PACKAGES = ("agents", "llm", "rag")  # the packages whose errors carry fixed codes


def raises_in_flight(tree: ast.AST) -> list[int]:
    """Line numbers of every `raise <expr>` that runs while another exception may be in flight:
    in an `except` body or a `finally` body, at any depth (a `with`, an `if`, a nested `try`).
    A nested function body is not part of its enclosing handler, but it is walked as a scope of
    its own, with its own handlers."""
    found: list[int] = []

    def walk(node: ast.AST, in_flight: bool) -> None:
        if isinstance(node, ast.Raise) and node.exc is not None and in_flight:
            found.append(node.lineno)
        if isinstance(node, ast.Try | ast.TryStar):
            for child in [*node.body, *node.orelse]:
                walk(child, in_flight)
            for handler in node.handlers:
                for child in handler.body:
                    walk(child, True)
            for child in node.finalbody:
                walk(child, True)
            return
        scope = isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda)
        for child in ast.iter_child_nodes(node):
            walk(child, False if scope else in_flight)

    walk(tree, False)
    return found


def violations(root: Path) -> list[str]:
    problems = []
    for package in PACKAGES:
        for module in sorted((root / package).rglob("*.py")):
            tree = ast.parse(module.read_text(encoding="utf-8"))
            problems += [
                f"{module.relative_to(root).as_posix()}:{n}" for n in raises_in_flight(tree)
            ]
    return problems


def test_no_code_is_raised_inside_an_except_or_finally_block():
    assert violations(SRC) == []


# --- the check bites: each plant is flagged, each clean form passes ---

CLEAN = {
    "flag then raise": (
        "def f():\n    failed = False\n    try:\n        x()\n    except OSError:\n"
        "        failed = True\n    if failed:\n        raise E()\n"
    ),
    "a bare re-raise": "def f():\n    try:\n        x()\n    except OSError:\n        raise\n",
    "a raise in the try body": (
        "def f():\n    try:\n        raise E()\n    except OSError:\n        pass\n"
    ),
    "a raise in the else block": (
        "def f():\n    try:\n        x()\n    except OSError:\n        pass\n    else:\n"
        "        raise E()\n"
    ),
}
PLANTS = {
    "from None": (
        "def f():\n    try:\n        x()\n    except OSError:\n        raise E() from None\n"
    ),
    "no from": "def f():\n    try:\n        x()\n    except OSError:\n        raise E()\n",
    "from the handler's name": (
        "def f():\n    try:\n        x()\n    except OSError as err:\n        raise E() from err\n"
    ),
    "the handler's own name": (
        "def f():\n    try:\n        x()\n    except OSError as err:\n        raise err\n"
    ),
    "inside an if": (
        "def f(y):\n    try:\n        x()\n    except OSError:\n        if y:\n"
        "            raise E()\n"
    ),
    "inside a with": (
        "def f(y):\n    try:\n        x()\n    except OSError:\n        with y:\n"
        "            raise E()\n"
    ),
    "inside finally": "def f():\n    try:\n        x()\n    finally:\n        raise E()\n",
    "in a nested handler": (
        "def f():\n    try:\n        x()\n    except OSError:\n        try:\n            y()\n"
        "        except ValueError:\n            raise E()\n"
    ),
    "in a try nested in a handler": (
        "def f():\n    try:\n        x()\n    except OSError:\n        try:\n            y()\n"
        "        finally:\n            pass\n        raise E()\n"
    ),
    "in an async function": (
        "async def f():\n    try:\n        x()\n    except OSError:\n        raise E()\n"
    ),
    "a nested function's own handler": (
        "def f():\n    try:\n        x()\n    except OSError:\n        def g():\n"
        "            try:\n                y()\n            except ValueError:\n"
        "                raise E()\n"
    ),
    "a nested function's own finally": (
        "def f():\n    try:\n        x()\n    except OSError:\n        def g():\n"
        "            try:\n                y()\n            finally:\n                raise E()\n"
    ),
}


@pytest.mark.parametrize("name", CLEAN)
def test_the_clean_forms_pass(name):
    assert raises_in_flight(ast.parse(CLEAN[name])) == []


@pytest.mark.parametrize("name", PLANTS)
def test_each_plant_is_flagged(name):
    assert len(raises_in_flight(ast.parse(PLANTS[name]))) == 1


def test_a_function_defined_in_a_handler_is_its_own_scope():
    source = (
        "def f():\n    try:\n        x()\n    except OSError:\n"
        "        def g():\n            raise E()\n        return g\n"
    )
    assert raises_in_flight(ast.parse(source)) == []  # the raise runs later, outside the handler


def test_the_walk_reaches_every_module_of_the_three_packages(tmp_path):
    for package in PACKAGES:
        (tmp_path / package / "sub").mkdir(parents=True)
    (tmp_path / "rag" / "sub" / "m.py").write_text(PLANTS["from None"], encoding="utf-8")
    assert violations(tmp_path) == ["rag/sub/m.py:5"]
    (tmp_path / "rag" / "sub" / "m.py").write_text(CLEAN["flag then raise"], encoding="utf-8")
    assert violations(tmp_path) == []


# --- the answer channel (ADR 0052, O7 (a)): only the owner's terminal supplies an answer ---


def _calls_to_input(tree: ast.AST) -> list[str]:
    """The enclosing function of each call to the builtin `input`."""
    found: list[str] = []

    def walk(node: ast.AST, function: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            function = node.name
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "input":
                found.append(function)
        for child in ast.iter_child_nodes(node):
            walk(child, function)

    walk(tree, "<module>")
    return found


def _uses_stdin(tree: ast.AST) -> bool:
    return any(
        isinstance(n, ast.Attribute)
        and n.attr == "stdin"
        and isinstance(n.value, ast.Name)
        and n.value.id == "sys"
        for n in ast.walk(tree)
    ) or any(
        isinstance(n, ast.ImportFrom)
        and n.module == "sys"
        and any(a.name == "stdin" for a in n.names)
        for n in ast.walk(tree)
    )


def answer_channel(root: Path) -> tuple[list[tuple[str, str]], list[str]]:
    inputs, stdin = [], []
    for module in sorted(root.rglob("*.py")):
        name = module.relative_to(root).as_posix()
        tree = ast.parse(module.read_text(encoding="utf-8"))
        inputs += [(name, function) for function in _calls_to_input(tree)]
        if _uses_stdin(tree):
            stdin.append(name)
    return inputs, stdin


def test_input_is_called_only_by_the_cli_answer_and_stdin_is_used_only_by_the_cli_and_mcp():
    inputs, stdin = answer_channel(SRC)
    assert inputs == [("cli.py", "_answer")]
    assert "cli.py" in stdin and set(stdin) <= {
        "agents/mcp.py",
        "cli.py",
    }  # mcp.py is not built yet


def test_the_answer_channel_check_bites(tmp_path):
    (tmp_path / "cli.py").write_text(
        "import sys\ndef _answer():\n    return input()\ndef main():\n    sys.stdin.isatty()\n",
        encoding="utf-8",
    )
    assert answer_channel(tmp_path) == ([("cli.py", "_answer")], ["cli.py"])  # the control
    (tmp_path / "engine.py").write_text("def ask():\n    return input('> ')\n", encoding="utf-8")
    (tmp_path / "agent.py").write_text("import sys\nx = sys.stdin.read()\n", encoding="utf-8")
    (tmp_path / "other.py").write_text("from sys import stdin\n", encoding="utf-8")
    inputs, stdin = answer_channel(tmp_path)
    assert ("engine.py", "ask") in inputs
    assert {"agent.py", "other.py"} <= set(stdin)
