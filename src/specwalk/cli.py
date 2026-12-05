"""Command-line entry point."""

import argparse
import sys

from specwalk.attempts import Refused
from specwalk.github import GhTransport
from specwalk.stage_a import setup


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="specwalk",
        description="Specwalk: stage A setup and date-safe collection.",
    )
    commands = parser.add_subparsers(dest="command")
    stage_a = commands.add_parser("stage-a", help="stage A setup")
    stage_a.add_subparsers(dest="action", required=True).add_parser(
        "setup", help="check the corpus commit and pin identities"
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
