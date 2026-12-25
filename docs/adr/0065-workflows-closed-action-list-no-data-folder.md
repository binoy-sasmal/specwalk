# 0065. Workflows use a closed list of actions and never name the data folder

**Status:** Proposed (2026-12-25; ticket #15, Part 1). Accepted when the PR that adds it is merged. No pinned model, provider, threshold, seed or attempt count changes, and pre-registration section 16 needs no row.

## Context

The repository is public, so Actions logs, artifacts and caches are too. Collection writes raw responses under `data/raw/`, and a holdout collection workflow must never publish them (CLAUDE.md section 1; #15). A search for the path in upload steps would miss `.`, `**`, `${{ github.workspace }}` and variables, so the check allows a closed list of actions instead. The holdout workflow does not exist yet.

## Decision

A test in `tests/test_workflows.py` reads every `.yml` and `.yaml` file in `.github/workflows` and fails unless every workflow keeps these rules:

- **Actions.** Only `actions/checkout`, with no inputs, and `astral-sh/setup-uv`, with `version` only. Any other action, local path or container image is refused. So is every other upload and cache action, in every workflow (`setup-uv` is allowed and may cache).
- **Jobs.** No reusable workflow (a job-level `uses`), `container` or `services`.
- **The data folder.** No string, key or value, names `data` as a word, in any case. The string `tests/test_metadata.py` does not match the pattern.
- **The uv cache.** No workflow string names `UV_CACHE_DIR`, in any case (Windows runners ignore the case of environment names). A script can still assemble the name.
- **Fail closed.** A workflow without jobs, a job that isn't a mapping, a job without a non-empty list of steps, a step without exactly one of `uses` and `run`, and a `uses` or `run` that isn't text are all `unreadable`. A file with two keys that YAML reads as equal (`a` twice, or `yes` and `on`) fails to load, because YAML would otherwise drop one of them unchecked.

Admitting another action or input takes a reviewed change to the list. The holdout collection PR must admit `enable-cache` for `astral-sh/setup-uv` only with the value `false`.

## Not covered

The test reads workflow files. It does not prove that a run publishes nothing.

- A `run` script, or a program it starts, that publishes the workspace without naming `data`: `tar` of `.`, `gh release upload`, `gh api`, `git push`, writing to `$GITHUB_STEP_SUMMARY`, or a glob such as `da*`. There is no command deny-list.
- What a script or the CLI prints to the log. The section 9.6 sentinel tests, not written yet, and the holdout workflow's own ticket must cover that.
- `setup-uv` may cache uv's own folder. Other ways to move that folder (`--cache-dir`, another environment variable, the project's uv settings) are not checked.
- Action versions are not pinned by this test.
- Keys such as `uses` and `container` are matched as written. Whether GitHub accepts other capitalisations is unchecked.
- Workflows that come from repository settings and are not files in the repository.

## Consequences

- Adding any action fails the tests until the list is changed.
- Any workflow string naming `data` fails, so cleaning up raw data in CI must be done in Python.
- `tests/test_workflows.py` is not yet a protected path in `scripts/merge_pr.py`.
