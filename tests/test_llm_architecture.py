"""llm/ makes exactly five flagged calls, each at a pinned place (C1.4, #95; ADR 0070).

The two reads of the registry file and the parse of its text, and the network transport's open
and its two reads (a reply, and a 400's body): an exact allow-list, so another read, an unsafe
YAML loader or an alias fails."""

import ast
import shutil
from pathlib import Path

import pytest
import yaml
from test_rag_sources import _reads

from specwalk.llm import registry
from specwalk.paths import REPO_ROOT

LLM = REPO_ROOT / "src" / "specwalk" / "llm"
ALLOWED = {
    ("registry.py", "load_registry", "REGISTRY_PATH.read_text"),
    ("registry.py", "load_registry", "yaml.load"),
    ("adapters/openai_compat.py", "_post", "_OPENER.open"),
    ("adapters/openai_compat.py", "_post", "response.read"),
    ("adapters/openai_compat.py", "_post", "error.read"),  # a 400's code only (ADR 0070)
}
YAML_LOAD = ("registry.py", "load_registry", "yaml.load")


class _Calls(ast.NodeVisitor):
    def __init__(self) -> None:
        self.stack: list[str] = []
        self.found: list[tuple[str, ast.Call]] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_Call(self, node: ast.Call) -> None:
        self.found.append((self.stack[-1] if self.stack else "<module>", node))
        self.generic_visit(node)


def llm_read_problems(package: Path) -> list[str]:
    """Fixed messages; an empty list means the package is clean."""
    problems = []
    flagged: list[tuple[str, str, str]] = []
    yaml_calls: list[tuple[str, str, str]] = []
    for module in sorted(package.rglob("*.py")):
        name = module.relative_to(package).as_posix()
        tree = ast.parse(module.read_text(encoding="utf-8"))
        visitor = _Calls()
        visitor.visit(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import | ast.ImportFrom):
                names = [a.name for a in node.names] + [getattr(node, "module", None) or ""]
                if "subprocess" in names:
                    problems.append("a module imports subprocess")
                if isinstance(node, ast.ImportFrom) and node.module == "yaml":
                    problems.append("a from-yaml import")
                if isinstance(node, ast.Import) and any(
                    a.name == "yaml" and a.asname for a in node.names
                ):
                    problems.append("an aliased yaml import")
        for function, call in visitor.found:
            triple = (name, function, ast.unparse(call.func))
            if _reads(call.func):
                flagged.append(triple)
            if triple[2].startswith("yaml."):
                yaml_calls.append(triple)
            if triple == YAML_LOAD and not _yaml_load_shape_ok(tree, call):
                problems.append("yaml.load has the wrong shape")
    if sorted(flagged) != sorted(ALLOWED):  # equal as multisets: each occurs exactly once
        problems.append("the flagged calls differ from the allow-list")
    if yaml_calls != [YAML_LOAD]:
        problems.append("a yaml call other than the one yaml.load")
    return problems


def _yaml_load_shape_ok(tree: ast.Module, call: ast.Call) -> bool:
    """One positional Name assigned from REGISTRY_PATH.read_text(...), one keyword Loader=Name."""
    if len(call.args) != 1 or not isinstance(call.args[0], ast.Name):
        return False
    if len(call.keywords) != 1 or call.keywords[0].arg != "Loader":
        return False
    loader = call.keywords[0].value
    if not (isinstance(loader, ast.Name) and loader.id == "_UniqueKeyLoader"):
        return False
    loaders = [
        n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "load_registry"
    ]
    for node in (n for fn in loaders for n in ast.walk(fn)):
        if (
            isinstance(node, ast.Assign)
            and [t.id for t in node.targets if isinstance(t, ast.Name)] == [call.args[0].id]
            and isinstance(node.value, ast.Call)
            and ast.unparse(node.value.func) == "REGISTRY_PATH.read_text"
        ):
            return True
    return False


def test_llm_reads_files_only_at_the_registry_path():
    assert llm_read_problems(LLM) == []
    assert issubclass(registry._UniqueKeyLoader, yaml.SafeLoader)


def edit(root: Path, module: str, old: str | None, new: str) -> None:
    path = root / module
    text = path.read_text(encoding="utf-8")
    if old is None:
        text += new
    else:
        assert old in text, "the planted edit found nothing to replace"
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")


PLANTS = {
    "second read_text": (
        "registry.py",
        None,
        "\n\ndef extra(p):\n    return Path(p).read_text()\n",
    ),
    "parameter path": ("registry.py", "REGISTRY_PATH.read_text(", "path.read_text("),
    "second yaml.load": (
        "registry.py",
        None,
        "\n\ndef extra(text):\n    return yaml.load(text, Loader=_UniqueKeyLoader)\n",
    ),
    "unsafe Loader": ("registry.py", "Loader=_UniqueKeyLoader)", "Loader=yaml.Loader)"),
    "unsafe_load": (
        "registry.py",
        "yaml.load(text, Loader=_UniqueKeyLoader)",
        "yaml.unsafe_load(text)",
    ),
    "literal argument": ("registry.py", "yaml.load(text,", 'yaml.load("a: 1",'),
    "aliased import": ("registry.py", None, "\nfrom yaml import unsafe_load as u\n"),
    "yaml alias": ("registry.py", "import yaml\n", "import yaml as y\n"),
    "open in base": ("base.py", None, "\n\ndef extra():\n    return open('x')\n"),
    "open outside _post": (
        "adapters/openai_compat.py",
        None,
        "\n\ndef extra():\n    _OPENER.open(None)\n",
    ),
    "subprocess": ("base.py", None, "\nimport subprocess\n"),
}


@pytest.mark.parametrize("plant", PLANTS)
def test_the_llm_architecture_check_bites(tmp_path, plant):
    copy = tmp_path / "llm"
    shutil.copytree(LLM, copy, ignore=shutil.ignore_patterns("__pycache__"))
    assert llm_read_problems(copy) == []  # negative control: the unmodified copy is clean
    edit(copy, *PLANTS[plant])
    assert llm_read_problems(copy) != []
