# 0011. Python tooling: uv, ruff, pyright, pytest

**Status:** Accepted (2026-12-05, Binoy)

## Context

CLAUDE.md section 5 proposed a Python 3.12 stack: `uv` for environments, `ruff` for lint and format, `pyright` or `mypy` for types and `pytest` for tests. It asked for the choice to be confirmed by ADR. The project skeleton (ticket #6) needs that toolchain fixed before later tickets build on it. The owner develops on Windows, so the toolchain must behave the same there and in CI.

## Decision

- **uv** manages Python 3.12 (`.python-version`), the environment and the lockfile. `uv.lock` is committed, and CI installs with `uv sync --locked`.
- **ruff** does both linting (`ruff check`) and formatting (`ruff format`), configured in `pyproject.toml`.
- **pyright** is the type checker, installed as a dev dependency and run as `uv run pyright`. mypy is not used.
- **pytest** is the test runner.
- The pull-request workflow runs all four on `ubuntu-latest` and `windows-latest`.

## Consequences

- Each tool's version is pinned by `uv.lock`. uv itself is pinned in the CI workflow, and changing it is a deliberate edit.
- The `pyright` PyPI package runs on Node.js. It uses the machine's Node.js if one is installed, and otherwise installs one through nodeenv on first run, which needs network access.
- Running CI on Windows catches path and line-ending problems early, but it makes each run slower.
