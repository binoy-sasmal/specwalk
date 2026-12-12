"""Command-line entry point. The console shows only fixed codes and IDs, never a traceback."""

import argparse
import sys
import traceback
import uuid

from specwalk import paths
from specwalk.attempts import Refused, reason_for
from specwalk.collect import collect_metadata
from specwalk.embedding import check_embedding, load_embedder, setup_embedding
from specwalk.github import GhTransport, TransportError
from specwalk.hub import HubDownloader
from specwalk.platforms import setup_platforms
from specwalk.stage_a import setup
from specwalk.text import collect_reserve, collect_text
from specwalk.tuning import draw_pairs, label_pairs


def _error_lines(error: BaseException) -> list[str]:
    """Types, fixed transport values and module:function:line frames; never a message (ADR-0019)."""
    lines: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        kind = type(current)
        lines.append(f"exception {kind.__module__}.{kind.__qualname__}")
        if isinstance(current, TransportError):
            errors = ",".join(current.graphql_errors)
            status = "null" if current.exit_status is None else current.exit_status
            failure = current.failure_kind or "null"
            stdout_kind = current.stdout_kind or "null"
            lines.append(
                f"  category={current.category} graphql_errors={errors}"
                f" exit_status={status} failure_kind={failure} stdout_kind={stdout_kind}"
            )
        lines += [
            f"  frame {frame.f_globals.get('__name__')}:{frame.f_code.co_name}:{line}"
            for frame, line in traceback.walk_tb(current.__traceback__)
        ]
        current = current.__cause__ or current.__context__
    return lines


def _record_error(error: BaseException) -> str:
    """Write the error record to the gitignored errors folder; return the file name."""
    try:
        paths.ERRORS_DIR.mkdir(parents=True, exist_ok=True)
        name = f"{uuid.uuid4().hex}.txt"
        text = "".join(f"{line}\n" for line in _error_lines(error))
        (paths.ERRORS_DIR / name).write_text(text, encoding="utf-8")
    except BaseException:  # its error, even ^C, would carry the original as context: show nothing
        return "unavailable"
    return name


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="specwalk",
        description="Specwalk: stage A setup and date-safe collection.",
    )
    commands = parser.add_subparsers(dest="command")
    stage_a = commands.add_parser("stage-a", help="stage A setup")
    actions = stage_a.add_subparsers(dest="action", required=True)
    actions.add_parser("setup", help="check the corpus commit and record the stage A identities")
    actions.add_parser("platforms", help="record the platform list and alias table")
    actions.add_parser(
        "embedding", help="download the embedding model and record its revision and digests"
    )
    actions.add_parser(
        "embedding-check",
        help="offline: verify the local model files and print their pooling and truncation facts",
    )
    collect = commands.add_parser("collect", help="date-safe collection")
    phases = collect.add_subparsers(dest="action", required=True)
    phases.add_parser("metadata", help="phase 1: development metadata and the bot list")
    phases.add_parser(
        "reserve", help="P1a reserve: fix membership from phase 1's metadata, before any text"
    )
    phases.add_parser("text", help="phase 2: development text, after phase 1 is merged")
    tune = commands.add_parser("tune", help="duplicate tuning (reads discussion text)")
    tuning = tune.add_subparsers(dest="action", required=True)
    tuning.add_parser("draw", help="score every pool pair and draw 100 (reads discussion text)")
    tuning.add_parser("label", help="label the drawn pairs, in a terminal")
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        if args.command == "tune":
            if args.action == "draw":
                return draw_pairs(GhTransport(), load_embedder)
            interactive = sys.stdin.isatty() and sys.stdout.isatty()
            return label_pairs(GhTransport(), interactive=interactive, read=input, write=print)
        if args.command == "collect":
            if args.action == "reserve":
                return collect_reserve(GhTransport())
            if args.action == "text":
                return collect_text(GhTransport())
            return collect_metadata(GhTransport())
        if args.action == "platforms":
            return setup_platforms(GhTransport(warning_ids=True))
        if args.action == "embedding-check":
            return check_embedding()
        if args.action == "embedding":
            return setup_embedding(GhTransport(warning_ids=True), HubDownloader())
        return setup(GhTransport(warning_ids=True))
    except Refused as refusal:
        print(f"refused: {refusal.reason.value}", file=sys.stderr)
        return 1
    except (Exception, KeyboardInterrupt) as error:
        name = _record_error(error)
        print(f"aborted: {reason_for(error).value} (error record: {name})", file=sys.stderr)
        return 1
