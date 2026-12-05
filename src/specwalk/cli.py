"""Command-line entry point. Subcommands arrive with the stage A setup and collector tickets."""

import argparse


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="specwalk",
        description="Specwalk: stage A setup and date-safe collection.",
    )
    parser.parse_args(argv)
    parser.print_help()
    return 0
