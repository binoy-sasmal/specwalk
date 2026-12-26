"""The import graph and the forbidden constructs of `agents/` (C2.1a, #127; ADR 0050, plan 2.1).

The whole table is encoded now, so each later ticket only adds a module to it. A planted-defect
test per rule shows the check bites, each against a clean copy of the same module. The check
guards against ordinary edits, not deliberate obfuscation (ADR 0050)."""

import ast
import importlib
import inspect
import re
import shutil
import sys
from pathlib import Path

import pytest
from test_rag_sources import _reads

from specwalk.paths import REPO_ROOT

AGENTS = REPO_ROOT / "src" / "specwalk" / "agents"
ALL = None  # every name of the module may be imported
AG = "specwalk.agents."
PROPOSERS = {"interviewer.py", "scout.py", "experiment.py", "spec_writer.py", "baseline.py"}
_RAG = {
    f"specwalk.rag.{n}": ALL
    for n in ("retrieve", "diagnostics", "config", "sources", "prompts", "chunk")
}


def _own(*names: str, rag: tuple[str, ...] = ()) -> dict:
    return {AG + n: ALL for n in names} | {f"specwalk.rag.{n}": ALL for n in rag}


# module -> {imported specwalk module (and its submodules): names allowed, or ALL}
GRAPH: dict[str, dict] = {
    "__init__.py": {},
    "__main__.py": _own("mcp"),
    "errors.py": {"specwalk.rag.config": ALL},
    "log.py": {
        "specwalk.rag.run": {"create_run_dir", "run_folder", "RUN_ID"},
        "specwalk.clock": ALL,
    }
    | _own("errors"),
    "state.py": _own("errors", rag=("config",)),
    # `config` for RagConfig and Corpus: ADR 0050's consequences predicted it (ADR 0054)
    "scout_tools.py": _own("errors", rag=("retrieve", "chunk", "prompts", "config")),
    "checks.py": _own("errors", rag=("retrieve", "chunk", "prompts")),
    "fingerprint.py": _own(
        "errors",
        "scout_tools",
        "interviewer",
        "scout",
        "experiment",
        "spec_writer",
        "spec_md",
        "baseline",
        rag=("chunk", "prompts", "diagnostics", "sources", "config"),
    ),  # fmt: skip
    "gateway.py": {
        "specwalk.llm": ALL,
        "specwalk.rag.runner": {"call_with_retries"},
        "specwalk.rag.run": {"run_identity", "fingerprint"},
    }
    | _own(
        "errors",
        "log",
        "state",
        "fingerprint",
        rag=("retrieve", "diagnostics", "config", "sources", "prompts"),
    ),  # fmt: skip
    "engine.py": _own(
        "errors",
        "gateway",
        "log",
        "state",
        "fingerprint",
        "scout_tools",
        "checks",
        "interviewer",
        "scout",
        "experiment",
        "spec_writer",
        "spec_md",
        "baseline",
        rag=("config", "sources", "diagnostics"),  # diagnostics: the experiment's measuring side
    ),  # fmt: skip
    "spec_md.py": _own("errors", "state", rag=("prompts", "config")),
    "mcp.py": _own("errors", "engine", "gateway"),
    **{name: _own("errors") | {"specwalk.rag.prompts": {"escape_doc"}} for name in PROPOSERS},
}
SYS_ATTRIBUTES = {"stdin", "stdout", "stderr"}  # mcp.py only; stderr carries fixed codes (2.12)
BANNED_MODULES = {"importlib", "builtins", "subprocess", "socket", "urllib", "http", "shutil"}
PROPOSER_MODULES = {"__future__", "typing", "enum", "re", "pydantic", AG + "errors"}
PROPOSER_CALLS = {"eval", "exec", "getattr", "globals", "vars", "__import__"}
GATEWAY_CALLS = {"run_arms", "save_index", "create_run_dir"}
# The only calls that read, list, load or connect: (module, function, call) (N8)
READ_SITES = {
    ("log.py", "open_log", "sqlite3.connect"),
    ("log.py", "spec_sha256", "path.read_bytes"),
    ("gateway.py", "from_registry", "load_registry"),
}
# The only function that writes: `Log.write_spec`, for `spec.md` (ADR 0056) or `stopped.md`
# (ADR 0080). A call that writes, by any of the spellings below, is flagged anywhere else (ADR 0057,
# audit A11): a method named like a writer, a
# resolved `os` function (through `import os as o` and `from os import replace`), `Path.replace`
# (a leaf `replace` with one positional argument; `str.replace` takes two), and `open` with a
# mode that writes or can't be read. `shutil` is a banned module, so `shutil.move` can't appear.
# shortcut: an assignment alias (`r = os.replace`) and a star import (`from os import *`) are not
# resolved (an `os.open` call is always flagged, whatever its flags, which is the safe side);
# close them when a second writer is due
WRITE_SITES = {("log.py", "write_spec")}
WRITE_CALLS = {"write_text", "write_bytes", "touch", "mkdir", "makedirs"} | {
    "unlink", "rmdir", "rmtree", "rename",
}  # fmt: skip
WRITE_NAMES = {
    "os.replace", "os.rename", "os.renames", "os.remove", "os.unlink", "os.rmdir",
    "os.removedirs", "os.truncate", "os.mkdir", "os.makedirs",
}  # fmt: skip
WRITE_MODE_CHARS = set("wax+")


def _target_allowed(table: dict, module: str, name: str | None) -> bool:
    keys = [k for k in table if module == k or module.startswith(k + ".")]
    if not keys:
        return False
    allowed = table[max(keys, key=len)]
    return allowed is ALL or (name is not None and name in allowed)


def _allowed(table: dict, module: str, name: str | None) -> bool:
    """`from A import b` is fine if A permits b, or if the submodule A.b is permitted whole."""
    return _target_allowed(table, module, name) or (
        name is not None and _target_allowed(table, f"{module}.{name}", None)
    )


class _Walk(ast.NodeVisitor):
    def __init__(self) -> None:
        self.stack: list[str] = []
        self.calls: list[tuple[str, ast.Call]] = []

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._function(node)

    def visit_Call(self, node: ast.Call) -> None:
        self.calls.append((self.stack[-1] if self.stack else "<module>", node))
        self.generic_visit(node)


def _imports(name: str, tree: ast.Module) -> list[str]:
    problems = []
    table = GRAPH[name]
    proposer = name in PROPOSERS
    for node in ast.walk(tree):
        if not isinstance(node, ast.Import | ast.ImportFrom):
            continue
        if isinstance(node, ast.ImportFrom) and node.level:
            problems.append(f"{name}: relative-import")
            continue
        if proposer and isinstance(node, ast.Import):
            problems.append(f"{name}: proposer-import")
            continue
        pairs = (
            [(node.module or "", a.name) for a in node.names]
            if isinstance(node, ast.ImportFrom)
            else [(a.name, None) for a in node.names]
        )
        for module, imported in pairs:
            top = module.split(".")[0]
            if proposer:
                problems += _proposer_import(name, module, imported)
            banned = {top, imported} & (BANNED_MODULES | {"sys", "sqlite3"})
            if banned & BANNED_MODULES:
                problems.append(f"{name}: banned-module")
            if "sys" in banned and name != "mcp.py":
                problems.append(f"{name}: sys-outside-mcp")
            # `from sys import x` and `import sys as s` hide uses from the attribute rule below
            if top == "sys" and (isinstance(node, ast.ImportFrom) or node.names[0].asname):
                problems.append(f"{name}: sys-use")
            if "sqlite3" in banned and name != "log.py":
                problems.append(f"{name}: sqlite3-outside-log")
            if top == "specwalk":
                if not _allowed(table, module, imported):
                    problems.append(f"{name}: import-table")
            elif top not in sys.stdlib_module_names and top != "pydantic":
                problems.append(f"{name}: third-party-import")
    return problems


def _proposer_import(name: str, module: str, imported: str | None) -> list[str]:
    if module not in PROPOSER_MODULES | {"specwalk.rag.prompts"} or imported in (None, "*"):
        return [f"{name}: proposer-import"]
    if module == "specwalk.rag.prompts" and imported != "escape_doc":
        return [f"{name}: proposer-import"]
    resolved = None
    try:
        resolved = getattr(importlib.import_module(module), imported, None)
    except ImportError:
        pass
    if resolved is None or inspect.ismodule(resolved):  # a module in disguise, or no such name
        return [f"{name}: proposer-name"]
    return []


def _aliases(tree: ast.Module) -> dict[str, str]:
    """The module's local names for imported things: `import os as o` gives {"o": "os"} and
    `from os import replace as r` gives {"r": "os.replace"}."""
    found: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                found[alias.asname or top] = alias.name if alias.asname else top
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                found[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return found


def _resolve(func: ast.expr, aliases: dict[str, str]) -> str:
    """The dotted name a call goes to, through the module's imports; "" if it is not a name."""
    if isinstance(func, ast.Name):
        return aliases.get(func.id, func.id)
    if isinstance(func, ast.Attribute):
        base = _resolve(func.value, aliases)
        return f"{base}.{func.attr}" if base else ""
    return ""


def _writes(call: ast.Call, leaf: str, resolved: str) -> bool:
    """Whether the call writes, renames, deletes or creates, by name or by an `open` mode."""
    if leaf in WRITE_CALLS or resolved in WRITE_NAMES:
        return True
    if leaf == "replace":  # `Path.replace(target)`: one positional; `str.replace(a, b)` has two
        return len(call.args) == 1 and not call.keywords
    if "open" not in (leaf, resolved.rsplit(".", 1)[-1]):  # `from io import open as o` too
        return False
    builtin = resolved in ("open", "io.open")  # the file name comes first, then the mode
    positional = call.args[1:] if builtin else call.args  # `Path.open(mode)`: the mode first
    keyword = [k.value for k in call.keywords if k.arg == "mode"]
    for given in [*positional, *keyword]:
        if not (isinstance(given, ast.Constant) and isinstance(given.value, str)):
            return True  # a mode that can't be read here is not known to be read-only
        if WRITE_MODE_CHARS & set(given.value):
            return True
    return False


def _constructs(name: str, tree: ast.Module, sites: dict) -> list[str]:
    problems = []
    walk = _Walk()
    walk.visit(tree)
    aliases = _aliases(tree)
    for function, call in walk.calls:
        called = ast.unparse(call.func)
        leaf = call.func.id if isinstance(call.func, ast.Name) else getattr(call.func, "attr", "")
        resolved = _resolve(call.func, aliases)
        stdin_read = name == "mcp.py" and called == "sys.stdin.readline"  # counted as a stdin site
        if _reads(call.func) and (name, function, called) not in READ_SITES and not stdin_read:
            problems.append(f"{name}: read-call")
        if _writes(call, leaf, resolved) and (name, function) not in WRITE_SITES:
            problems.append(f"{name}: write-call")
        if leaf == "connect":
            sites["connect"].append((name, function))
        if called == "input":
            sites["stdin"].append(name)
        if name == "gateway.py" and leaf in GATEWAY_CALLS:
            problems.append(f"{name}: gateway-call")
        if name in PROPOSERS and called in PROPOSER_CALLS:
            problems.append(f"{name}: proposer-call")
    sanctioned: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "__import__":
            problems.append(f"{name}: dunder-import")
        if not isinstance(node, ast.Attribute):
            continue
        if name in PROPOSERS and node.attr.startswith("__") and node.attr.endswith("__"):
            problems.append(f"{name}: dunder-attribute")
        if isinstance(node.value, ast.Name) and node.value.id == "sys":
            if name == "mcp.py" and node.attr in SYS_ATTRIBUTES:
                sanctioned.add(id(node.value))
            else:
                problems.append(f"{name}: sys-use")
        if ast.unparse(node) == "sys.stdin":
            sites["stdin"].append(name)
    for node in ast.walk(tree):  # `sys` used bare, or passed around, escapes the attribute rule
        if isinstance(node, ast.Name) and node.id == "sys" and id(node) not in sanctioned:
            if name == "mcp.py":
                problems.append(f"{name}: sys-use")
    return problems


def agents_problems(package: Path) -> list[str]:
    """Fixed messages `<module>: <rule>`; an empty list means the package is clean."""
    problems: list[str] = []
    sites: dict = {"connect": [], "stdin": []}
    for module in sorted(package.rglob("*.py")):
        name = module.relative_to(package).as_posix()
        if name not in GRAPH:
            problems.append(f"{name}: not-in-the-table")
            continue
        tree = ast.parse(module.read_text(encoding="utf-8"))
        problems += _imports(name, tree) + _constructs(name, tree, sites)
    if sites["connect"] != [("log.py", "open_log")]:
        problems.append("log.py: connect-site")
    if sites["stdin"] != (["mcp.py"] if (package / "mcp.py").exists() else []):
        problems.append("mcp.py: stdin-site")  # exactly one, in mcp.py, once mcp.py exists
    return sorted(set(problems))


def test_the_real_agents_package_is_clean():
    assert agents_problems(AGENTS) == []
    assert {p.name for p in AGENTS.glob("*.py")} <= set(GRAPH)  # every module is in the table


# --- one clean module per table row: the negative control for every plant below ---

PROPOSER = (
    "from __future__ import annotations\n"
    "from enum import StrEnum\n"
    "from re import compile\n"
    "from typing import Annotated\n"
    "from pydantic import BaseModel\n"
    "from specwalk.agents.errors import STRICT\n"
    "class Proposal(BaseModel):\n"
    "    model_config = STRICT\n"
    "    def __init__(self, **data):\n"
    "        pass\n"
)
CLEAN = {
    "gateway.py": (
        "from specwalk.llm.registry import load_registry\n"
        "from specwalk.rag.run import fingerprint, run_identity\n"
        "from specwalk.rag.runner import call_with_retries\n"
        "from specwalk.rag import retrieve\n"
        "from specwalk.agents.log import Log\n"
        "class Gateway:\n"
        "    def from_registry(self):\n"
        "        return load_registry()\n"
    ),
    "engine.py": (
        "from specwalk.agents.gateway import Gateway\nfrom specwalk.agents.log import Log\n"
        "from specwalk.rag.config import frozen_corpus\nfrom specwalk.agents import checks\n"
        "from specwalk.rag import diagnostics\n"
    ),
    "mcp.py": (
        "import json\nimport sys\nfrom specwalk.agents.engine import start\n"
        "line = sys.stdin.readline()\nsys.stdout.write(json.dumps(line))\nsys.stderr.write('x')\n"
    ),
    "__main__.py": "from specwalk.agents import mcp\n",
    "state.py": "from specwalk.rag.config import RagConfig\n",
    "checks.py": "from specwalk.rag.retrieve import tokens\n",
    "scout_tools.py": "from specwalk.rag.chunk import Chunk\n",
    "fingerprint.py": "from specwalk.agents.scout_tools import ScoutTools\n",
    **{name: PROPOSER for name in PROPOSERS},
}
# plant id -> (module, appended source, the rule that must be named)
PLANTS = {
    # every module
    "second connect": (
        "log.py",
        "\n\ndef extra():\n    return sqlite3.connect(':memory:')\n",
        "connect-site",
    ),
    "connect elsewhere": ("state.py", "\nimport sqlite3\nsqlite3.connect('x')\n", "connect-site"),
    "sqlite3 outside log": ("state.py", "\nimport sqlite3\n", "sqlite3-outside-log"),
    "from sqlite3 import connect": (
        "state.py",
        "\nfrom sqlite3 import connect\nconnect('x')\n",
        "sqlite3-outside-log",
    ),
    "open": ("state.py", "\nopen('x')\n", "read-call"),
    "read_text": ("state.py", "\nfrom pathlib import Path\nPath('x').read_text()\n", "read-call"),
    "glob": ("log.py", "\n\ndef extra(p):\n    return p.glob('*')\n", "read-call"),
    "rglob": ("log.py", "\n\ndef extra(p):\n    return p.rglob('*')\n", "read-call"),
    "load elsewhere": ("engine.py", "\ndef extra(f):\n    return f.load_registry()\n", "read-call"),
    "subprocess": ("log.py", "\nimport subprocess\n", "banned-module"),
    "socket": ("state.py", "\nimport socket\n", "banned-module"),
    "urllib": ("state.py", "\nimport urllib.request\n", "banned-module"),
    "urllib from": ("state.py", "\nfrom urllib import request\n", "banned-module"),
    "http": ("state.py", "\nimport http.client\n", "banned-module"),
    "importlib": ("log.py", "\nimport importlib\n", "banned-module"),
    "__import__": ("log.py", "\nx = __import__('os')\n", "dunder-import"),
    "builtins": ("state.py", "\nimport builtins\n", "banned-module"),
    "sys outside mcp": ("log.py", "\nimport sys\n", "sys-outside-mcp"),
    "sys from typing": ("log.py", "\nfrom typing import sys\n", "sys-outside-mcp"),
    "sys use": ("engine.py", "\nimport sys\nsys.exit()\n", "sys-outside-mcp"),
    "third party": ("state.py", "\nimport requests\n", "third-party-import"),
    "relative import": ("state.py", "\nfrom . import log\n", "relative-import"),
    "a module outside the table": ("surprise.py", "x = 1\n", "not-in-the-table"),
    "a second stdin read": ("mcp.py", "\nextra = sys.stdin.readline()\n", "stdin-site"),
    "stdin in the engine": ("engine.py", "\nline = input()\n", "stdin-site"),
    "mcp uses another sys attribute": ("mcp.py", "\nsys.exit(1)\n", "sys-use"),
    "mcp passes sys around": ("mcp.py", "\nalias = sys\nalias.exit(1)\n", "sys-use"),
    "mcp from sys import": (
        "mcp.py",
        "\nfrom sys import stdin\nfor line in stdin:\n    pass\n",
        "sys-use",
    ),
    "mcp aliases sys": ("mcp.py", "\nimport sys as s\ns.exit(1)\n", "sys-use"),
    "engine writes a file": (
        "engine.py",
        "\ndef extra(p):\n    p.write_bytes(b'')\n",
        "write-call",
    ),
    "log reads outside spec_sha256": (
        "log.py",
        "\n\ndef extra(path):\n    return path.read_bytes()\n",
        "read-call",
    ),
    "log writes outside write_spec": (
        "log.py",
        "\n\ndef extra(p):\n    p.write_text('x')\n",
        "write-call",
    ),
    "os.replace in state": ("state.py", "\nimport os\nos.replace('a', 'b')\n", "write-call"),
    # audit A11: the spellings the first check missed
    "from os import replace": (
        "state.py",
        "\nfrom os import replace\nreplace('a', 'b')\n",
        "write-call",
    ),
    "from os import replace as": (
        "state.py",
        "\nfrom os import replace as r\nr('a', 'b')\n",
        "write-call",
    ),
    "import os as o": ("state.py", "\nimport os as o\no.replace('a', 'b')\n", "write-call"),
    "os.remove": ("state.py", "\nimport os\nos.remove('a')\n", "write-call"),
    "os.makedirs": ("engine.py", "\nimport os\nos.makedirs('a')\n", "write-call"),
    "Path.replace": ("state.py", "\ndef extra(p, q):\n    p.replace(q)\n", "write-call"),
    "open for writing": ("state.py", "\nopen('x', 'w')\n", "write-call"),
    "open for appending": ("state.py", "\nopen('x', mode='a')\n", "write-call"),
    "open exclusive": ("state.py", "\nopen('x', 'xb')\n", "write-call"),
    "open read and write": ("state.py", "\nopen('x', 'r+')\n", "write-call"),
    "open with a mode in a variable": ("state.py", "\nopen('x', mode)\n", "write-call"),
    "io.open for writing": ("state.py", "\nimport io\nio.open('x', 'w')\n", "write-call"),
    "open as another name": (
        "state.py",
        "\nfrom io import open as o\no('x', 'w')\n",
        "write-call",
    ),
    "Path.open for writing": ("state.py", "\ndef extra(p):\n    p.open('w')\n", "write-call"),
    "Path.open mode=": ("state.py", "\ndef extra(p):\n    p.open(mode='a')\n", "write-call"),
    "shutil": ("state.py", "\nimport shutil\n", "banned-module"),
    "from shutil import move": ("state.py", "\nfrom shutil import move\n", "banned-module"),
    "shutil in the log": ("log.py", "\nimport shutil\n", "banned-module"),
    "mkdir in the gateway": ("gateway.py", "\ndef extra(p):\n    p.mkdir()\n", "write-call"),
    # the table
    "spec_md imports rag.retrieve": (
        "spec_md.py",
        "\nfrom specwalk.rag import retrieve\n",
        "import-table",
    ),
    "spec_md imports the log": (
        "spec_md.py",
        "\nfrom specwalk.agents.log import Log\n",
        "import-table",
    ),
    "log imports the runner": (
        "log.py",
        "\nfrom specwalk.rag.runner import call_with_retries\n",
        "import-table",
    ),
    "log imports llm": ("log.py", "\nfrom specwalk.llm import registry\n", "import-table"),
    "log imports a rag.run name": (
        "log.py",
        "\nfrom specwalk.rag.run import save_index\n",
        "import-table",
    ),
    "log imports rag.run whole": ("log.py", "\nfrom specwalk.rag import run\n", "import-table"),
    "state imports a track a module": ("state.py", "\nimport specwalk.collect\n", "import-table"),
    "engine imports llm.registry": (
        "engine.py",
        "\nfrom specwalk.llm import registry\n",
        "import-table",
    ),
    "engine imports llm.adapters": (
        "engine.py",
        "\nfrom specwalk.llm.adapters import openai_compat\n",
        "import-table",
    ),
    "engine imports llm.base": ("engine.py", "\nimport specwalk.llm.base\n", "import-table"),
    "engine imports the runner": (
        "engine.py",
        "\nfrom specwalk.rag.runner import call_with_retries\n",
        "import-table",
    ),
    "engine imports rag.retrieve": (
        "engine.py",
        "\nfrom specwalk.rag import retrieve\n",
        "import-table",
    ),
    "engine imports rag.run": ("engine.py", "\nfrom specwalk.rag import run\n", "import-table"),
    "experiment imports rag.config": (
        "experiment.py",
        "\nfrom specwalk.rag.config import CAPS\n",
        "proposer-import",
    ),
    "experiment imports rag.diagnostics": (
        "experiment.py",
        "\nfrom specwalk.rag import diagnostics\n",
        "proposer-import",
    ),
    "mcp imports llm.registry": ("mcp.py", "\nfrom specwalk.llm import registry\n", "import-table"),
    "mcp imports log": ("mcp.py", "\nfrom specwalk.agents.log import open_log\n", "import-table"),
    "mcp imports log as a module": (
        "mcp.py",
        "\nfrom specwalk.agents import log\n",
        "import-table",
    ),
    "mcp imports sqlite3": ("mcp.py", "\nimport sqlite3\n", "sqlite3-outside-log"),
    "mcp imports rag.run": ("mcp.py", "\nfrom specwalk.rag.run import RUN_ID\n", "import-table"),
    "mcp imports the runner": (
        "mcp.py",
        "\nfrom specwalk.rag.runner import call_with_retries\n",
        "import-table",
    ),
    "gateway imports a runner name": (
        "gateway.py",
        "\nfrom specwalk.rag.runner import run_arms\n",
        "import-table",
    ),
    "gateway imports create_run_dir": (
        "gateway.py",
        "\nfrom specwalk.rag.run import create_run_dir\n",
        "import-table",
    ),
    "gateway imports rag.run whole": (
        "gateway.py",
        "\nfrom specwalk.rag import run\n",
        "import-table",
    ),
    "gateway imports the engine": (
        "gateway.py",
        "\nfrom specwalk.agents.engine import start\n",
        "import-table",
    ),
    "gateway calls run_arms": (
        "gateway.py",
        "\ndef extra(r):\n    return r.run_arms()\n",
        "gateway-call",
    ),
    "gateway calls save_index": (
        "gateway.py",
        "\ndef extra():\n    save_index()\n",
        "gateway-call",
    ),
    "gateway calls create_run_dir": (
        "gateway.py",
        "\ndef extra():\n    create_run_dir('x')\n",
        "gateway-call",
    ),
    "gateway reads elsewhere": (
        "gateway.py",
        "\ndef extra(r):\n    return r.load_registry()\n",
        "read-call",
    ),
    "scout_tools imports the log": (
        "scout_tools.py",
        "\nfrom specwalk.agents.log import Log\n",
        "import-table",
    ),
    "scout_tools imports the gate": (
        "scout_tools.py",
        "\nfrom specwalk.rag.sources import read_corpus\n",
        "import-table",
    ),
    "checks imports llm": ("checks.py", "\nfrom specwalk.llm import registry\n", "import-table"),
    "fingerprint imports the gateway": (
        "fingerprint.py",
        "\nfrom specwalk.agents.gateway import Gateway\n",
        "import-table",
    ),
    "__main__ imports the engine": (
        "__main__.py",
        "\nfrom specwalk.agents import engine\n",
        "import-table",
    ),
    # proposers
    "proposer: import re": ("interviewer.py", "\nimport re\n", "proposer-import"),
    "proposer: import typing": ("scout.py", "\nimport typing\n", "proposer-import"),
    "proposer: import specwalk.rag.prompts": (
        "experiment.py",
        "\nimport specwalk.rag.prompts\n",
        "proposer-import",
    ),
    "proposer: from specwalk import rag": (
        "baseline.py",
        "\nfrom specwalk import rag\n",
        "proposer-import",
    ),
    "proposer: from typing import sys": (
        "interviewer.py",
        "\nfrom typing import sys\n",
        "proposer-name",
    ),
    "proposer: a name that does not resolve": (
        "interviewer.py",
        "\nfrom typing import nothing_here\n",
        "proposer-name",
    ),
    "proposer: a star import": ("interviewer.py", "\nfrom re import *\n", "proposer-import"),
    "proposer: a module not on its list": (
        "interviewer.py",
        "\nfrom json import dumps\n",
        "proposer-import",
    ),
    "proposer: another rag.prompts name": (
        "scout.py",
        "\nfrom specwalk.rag.prompts import template_sha256\n",
        "proposer-import",
    ),
    "proposer: another agents module": (
        "scout.py",
        "\nfrom specwalk.agents.log import Log\n",
        "proposer-import",
    ),
    "proposer: importlib": ("experiment.py", "\nimport importlib\n", "proposer-import"),
    "proposer: from importlib": (
        "experiment.py",
        "\nfrom importlib import import_module\n",
        "banned-module",
    ),
    "proposer: __import__": ("interviewer.py", "\nx = __import__('os')\n", "dunder-import"),
    "proposer: sys": ("interviewer.py", "\nimport sys\n", "proposer-import"),
    "proposer: builtins": ("interviewer.py", "\nimport builtins\n", "proposer-import"),
    "proposer: getattr": ("scout.py", "\nx = getattr(object, 'y')\n", "proposer-call"),
    "proposer: eval": ("scout.py", "\nx = eval('1')\n", "proposer-call"),
    "proposer: exec": ("scout.py", "\nexec('1')\n", "proposer-call"),
    "proposer: globals": ("scout.py", "\nx = globals()\n", "proposer-call"),
    "proposer: vars": ("scout.py", "\nx = vars()\n", "proposer-call"),
    "proposer: dunder attribute": ("scout.py", "\nx = compile.__globals__\n", "dunder-attribute"),
    "proposer: super().__init__": (
        "baseline.py",
        "\nclass Sub(Proposal):\n    def __init__(self):\n        super().__init__()\n",
        "dunder-attribute",
    ),
}


def planted_copy(tmp_path: Path, module: str) -> Path:
    copy = tmp_path / "agents"
    shutil.copytree(AGENTS, copy, ignore=shutil.ignore_patterns("__pycache__"))
    if module in CLEAN:  # a module that doesn't exist yet is written clean first
        (copy / module).write_text(CLEAN[module], encoding="utf-8")
    elif not (copy / module).exists():
        (copy / module).write_text("", encoding="utf-8")
    return copy


@pytest.mark.parametrize("plant", PLANTS)
def test_the_agents_architecture_check_bites(tmp_path, plant):
    module, source, rule = PLANTS[plant]
    copy = planted_copy(tmp_path, module)
    if module != "surprise.py":
        assert agents_problems(copy) == []  # negative control: the clean copy passes
    with (copy / module).open("a", encoding="utf-8") as handle:
        handle.write(source)
    assert any(problem.endswith(rule) for problem in agents_problems(copy))


@pytest.mark.parametrize("module", sorted(CLEAN))
def test_each_clean_control_module_passes_alone(tmp_path, module):
    assert agents_problems(planted_copy(tmp_path, module)) == []


def emitted_rules() -> set[str]:
    """Every `<module>: <rule>` string the check functions above can emit, read from this file."""
    checks = {"_imports", "_proposer_import", "_constructs", "agents_problems"}
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    rules = set()
    for function in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        for node in function.body if function.name in checks else []:
            for text in (n for n in ast.walk(node) if isinstance(n, ast.Constant)):
                match = re.fullmatch(r"(?:\S+)?: ([a-z0-9]+(?:-[a-z0-9]+)*)", str(text.value))
                if match:
                    rules.add(match.group(1))
    return rules


def test_every_rule_the_check_can_emit_has_a_plant():
    emitted = emitted_rules()
    assert len(emitted) >= 17  # the scan itself finds the rules, or this proves nothing
    assert {rule for _, _, rule in PLANTS.values()} == emitted


def _first_call(source: str) -> tuple[ast.Call, str, str]:
    tree = ast.parse(source)
    call = next(n for n in ast.walk(tree) if isinstance(n, ast.Call))
    leaf = call.func.id if isinstance(call.func, ast.Name) else getattr(call.func, "attr", "")
    return call, leaf, _resolve(call.func, _aliases(tree))


@pytest.mark.parametrize(
    "source",
    [
        "s.replace('a', 'b')",
        "s.replace('a', 'b', 1)",
        "d.replace(tzinfo=None)",
        "d.replace(year=2026, month=1)",
        "p.open()",
        "p.open('r')",
        "p.open('rb')",
        "open('data.txt')",  # the file name holds an `a`; only the mode is judged
        "open(f, 'rb')",
        "open(f, mode='r')",
        "io.open(f)",
        "os.path.join('a', 'b')",
        "os.getcwd()",
    ],
)
def test_ordinary_calls_are_not_write_calls(source):  # the controls for the plants above
    assert not _writes(*_first_call(source))


def test_os_open_is_always_flagged_whatever_its_flags():
    for source in ("os.open(p, os.O_RDONLY)", "os.open('x', 0)", "os.open(p, flags)"):
        assert _writes(*_first_call(source)), source


def test_the_alias_map_resolves_imported_names():
    tree = ast.parse("import os as o\nimport os.path\nfrom os import replace as r, remove\n")
    assert _aliases(tree) == {"o": "os", "os": "os", "r": "os.replace", "remove": "os.remove"}
    assert _resolve(ast.parse("o.path.join()").body[0].value.func, _aliases(tree)) == "os.path.join"  # type: ignore[attr-defined]


def test_a_package_with_mcp_but_no_stdin_read_fails_the_stdin_rule(tmp_path):
    copy = planted_copy(tmp_path, "mcp.py")
    assert agents_problems(copy) == []  # control: the clean mcp.py reads stdin once
    (copy / "mcp.py").write_text("import sys\nsys.stdout.write('x')\n", encoding="utf-8")
    assert agents_problems(copy) == ["mcp.py: stdin-site"]


def test_a_name_that_resolves_to_a_module_is_the_case_the_proposer_rule_is_for():
    # `typing` imports sys itself, so the name resolves to a module: the case the rule is for
    assert inspect.ismodule(getattr(importlib.import_module("typing"), "sys", None))
    assert not inspect.ismodule(importlib.import_module("typing").Annotated)
