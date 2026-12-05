"""Repo-rooted folders, so output lands in the right (ignored or watched) place from any cwd."""

from pathlib import Path

# shortcut: assumes an editable install from the repo checkout (uv's default); revisit if packaged
REPO_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = REPO_ROOT / "data" / "raw"  # gitignored: raw responses and gh error output
ERRORS_DIR = RAW_DIR / "errors"  # tracebacks of aborted runs, never printed to the console
MODELS_DIR = REPO_ROOT / "models"  # gitignored: downloaded model files
MANIFESTS_DIR = REPO_ROOT / "manifests"  # committed; watched by the protocol-timestamp workflow
