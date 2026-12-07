"""Repo-rooted folders, so output lands in the right (ignored or watched) place from any cwd."""

from pathlib import Path

# shortcut: assumes an editable install from the repo checkout (uv's default); revisit if packaged
REPO_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = REPO_ROOT / "data" / "raw"  # gitignored: raw responses
ERRORS_DIR = RAW_DIR / "errors"  # error records of aborted runs (ADR-0019)
MODELS_DIR = REPO_ROOT / "models"  # gitignored: downloaded model files
MANIFESTS_DIR = REPO_ROOT / "manifests"  # committed; watched by the protocol-timestamp workflow
