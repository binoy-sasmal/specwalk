"""Command-line entry point. The console shows only fixed codes and IDs, never a traceback."""

import argparse
import sys
import traceback
import uuid

from specwalk.attempts import Refused, reason_for
from specwalk.github import GhTransport
from specwalk.paths import ERRORS_DIR
from specwalk.stage_a import setup


def _record_error(error: BaseException) -> str:
    """Write the traceback to the gitignored errors folder; return the file name."""
    ERRORS_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.txt"
    (ERRORS_DIR / name).write_text("".join(traceback.format_exception(error)), encoding="utf-8")
    return name


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="specwalk",
        description="Specwalk: stage A setup and date-safe collection.",
    )
    commands = parser.add_subparsers(dest="command")
    stage_a = commands.add_parser("stage-a", help="stage A setup")
    stage_a.add_subparsers(dest="action", required=True).add_parser(
        "setup", help="check the corpus commit and record the stage A identities"
    )
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        return setup(GhTransport())
    except Refused as refusal:
        print(f"refused: {refusal.reason.value}", file=sys.stderr)
        return 1
    except (Exception, KeyboardInterrupt) as error:
        name = _record_error(error)
        print(f"aborted: {reason_for(error).value} (error record: {name})", file=sys.stderr)
        return 1
