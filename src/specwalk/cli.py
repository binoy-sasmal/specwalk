"""Command-line entry point. The console shows only fixed codes and IDs, never a traceback."""

import argparse
import re
import shutil
import sys
import textwrap
import traceback
import uuid

from specwalk import paths
from specwalk.agents import engine
from specwalk.agents.errors import AgentAborted, AgentRefused
from specwalk.agents.errors import Reason as AgentReason
from specwalk.agents.gateway import Gateway
from specwalk.agents.log import ENGAGEMENT_ID, SPEC_NAME, STOPPED_NAME
from specwalk.agents.state import ANSWER_MAX
from specwalk.attempts import Aborted, Refused, reason_for
from specwalk.collect import collect_metadata
from specwalk.duplicates import shown
from specwalk.embedding import check_embedding, load_embedder, setup_embedding
from specwalk.github import GhTransport, TransportError
from specwalk.hub import HubDownloader
from specwalk.llm.base import LlmAborted, LlmRefused
from specwalk.llm.base import Reason as LlmReason
from specwalk.platforms import setup_platforms
from specwalk.rag import config as rag_config
from specwalk.rag import diagnostics, sources
from specwalk.rag.config import RagAborted, RagRefused
from specwalk.rag.sources import SourceAborted, SourceRefused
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


_REFUSED = (AgentRefused, RagRefused, SourceRefused, LlmRefused)
_CODED = (*_REFUSED, AgentAborted, RagAborted, SourceAborted, LlmAborted, Aborted)


def _code(error: BaseException) -> str:
    """The fixed `code[:detail]` of a coded error: its reason and detail, never its message."""
    reason, detail = getattr(error, "reason"), getattr(error, "detail", None)  # noqa: B009
    code = reason.value if detail is None else f"{reason.value}:{detail}"
    where = getattr(error, "where", None)  # a validated demo-qNN ID, never question text
    return code if where is None else f"{code} ({where})"


def _answer(n: int, total: int, question: str) -> str:
    """The stakeholder's answer, typed here. A blank or over-long line is asked again."""
    # `shown` keeps LF and tab: show them as text, so a question is one line and can't forge
    # the CLI's own `result:`, `head:`, `spec:` or `stopped:` lines (ADR 0058, audit A08)
    text = shown(question).replace("\n", "\\n").replace("\t", "\\t")
    # wrapped here, prefix included, so the terminal wraps nothing itself and every line after
    # the first starts with two spaces (ADR 0082). Half the width for text that is not ASCII,
    # since one of its characters can take two columns
    columns = shutil.get_terminal_size().columns
    width = max(columns if text.isascii() else columns // 2, 20)
    prefix = f"[{n}/{total}] "
    for line in textwrap.wrap(text, width, initial_indent=prefix, subsequent_indent="  "):
        print(line)
    while True:
        closed, line = False, ""
        try:
            line = input("> ")
        except EOFError:
            closed = True
        if closed:
            raise AgentAborted(AgentReason.ANSWER_INPUT_CLOSED)
        if line.strip() and len(line) <= ANSWER_MAX:
            return line
        print(f"answer must be 1 to {ANSWER_MAX} characters")


def _embedding_record() -> bytes:
    """The working-tree embedding record, as `embedding-check` reads it. `load_embedder` then
    checks the local model files against it: that proves they match the file on disk, not that
    the record is frozen (ADR 0055). A missing record is empty bytes, which it aborts on."""
    try:
        return (paths.MANIFESTS_DIR / "embedding.json").read_bytes()
    except OSError:
        return b""


def _embedding_progress(done: int, total: int) -> None:
    print(f"embedding: {done}/{total}")


def _resume_hint(engagement_id: str | None) -> str:
    return f"; resume with: specwalk discover --resume {engagement_id}" if engagement_id else ""


# a receipt as `head:` prints it. The digit bound keeps `int()` off a huge value, which raises
_HEAD = re.compile(r"([1-9][0-9]{0,8}):([0-9a-f]{64})")


def _stopped_line(engagement_id: str, sha: str) -> str:
    return f"stopped: runs/{engagement_id}/{STOPPED_NAME} sha256={sha}"


def _print_verified(
    engagement_id: str, checked: engine.Verified, receipt: tuple[int, str] | None
) -> None:
    """Fixed text, the phase's name, counts, hashes and the validated handle."""
    again = ("nothing", "baseline", "baseline and candidate")[checked.measured]
    print(f"verified: {checked.phase}, events: {checked.events}, measured again: {again}")
    print(f"head: {checked.head_seq}:{checked.head_hash}")
    if receipt is not None:  # the parsed number, never the typed value
        after = checked.events - receipt[0]
        print(f"receipt: matches event {receipt[0]}, later events not covered: {after}")
    if checked.stopped_sha256 is not None:
        print(f"{_stopped_line(engagement_id, checked.stopped_sha256)} (matches the log)")
    if checked.spec_sha256 is None:
        print("spec: none recorded in the log")
    else:
        print(
            f"spec: runs/{engagement_id}/{SPEC_NAME} sha256={checked.spec_sha256} (matches the log)"
        )


def _discover(args: argparse.Namespace) -> int:
    """`specwalk discover <request.md>` or `--resume <id>`: the owner is the stakeholder, typing
    in this terminal (ADR 0052). `--verify <id>` checks an engagement instead: it asks nothing and
    calls no model, so it needs no terminal (ADR 0073), and `--head` adds a receipt to check
    (ADR 0074). The family clauses print fixed codes only (decision rule 4)."""
    engagement_id = None  # set only once it is a valid handle: raw argv is never printed
    try:
        verifying = args.verify is not None  # an empty handle is still a handle to refuse
        # a tripwire against an agent host
        if not verifying and not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise AgentRefused(AgentReason.STAKEHOLDER_NOT_INTERACTIVE)
        if args.request is None:
            handle = args.verify if verifying else args.resume
            if not ENGAGEMENT_ID.fullmatch(handle):
                raise AgentAborted(AgentReason.ENGAGEMENT_ID_MALFORMED)
            engagement_id = handle
        receipt = None
        if args.head is not None:  # an empty value is still a value to refuse
            match = _HEAD.fullmatch(args.head)
            if match is None:
                raise AgentAborted(AgentReason.HEAD_MALFORMED)
            receipt = (int(match[1]), match[2])
        request = None if args.request is None else sources.read_demo_text(args.request)
        if request is not None:
            engine.check_request(request)  # before the corpus and the embedder are loaded
        corpus = rag_config.frozen_corpus()  # once, before anything is asked or created
        # the embedder loads first, then the question set is mapped against the corpus, all
        # before any model call: a typo in a heading aborts now (ADR 0055)
        bench = diagnostics.make_bench(
            corpus,
            sources.read_demo_records(),
            load_embedder(_embedding_record()),
            diagnostics.BASELINE,
            _embedding_progress,
        )
        gateway = Gateway.from_registry()
        if request is not None:
            engagement_id = engine.start(gateway, request, corpus=corpus, bench=bench)
        assert engagement_id is not None  # set by the handle or the start branch above
        print(f"engagement: {engagement_id}")
        if verifying:
            checked = engine.verify(
                gateway, engagement_id, corpus=corpus, bench=bench, receipt=receipt
            )
            _print_verified(engagement_id, checked, receipt)
            return 0  # every check passed, whatever the phase
        result = engine.run(gateway, engagement_id, _answer, corpus=corpus, bench=bench)
        print(
            f"result: {result.phase} ({result.reason}), questions asked: {result.questions}, "
            f"tool calls: {result.tool_calls}, findings: {result.findings}"
        )
        print(f"head: {result.head_seq}:{result.head_hash}")
        if result.experiment is not None:
            name, old, new, before, after, total, gained, lost, verdict = result.experiment
            print(
                f"experiment: {name} {old} -> {new}; hits {before}/{total} -> {after}/{total}, "
                f"gained {gained}, lost {lost} ({verdict})"
            )
        if result.spec_sha256 is not None:  # the path is built from the validated handle
            print(f"spec: runs/{engagement_id}/{SPEC_NAME} sha256={result.spec_sha256}")
        if result.stopped_sha256 is not None:
            print(_stopped_line(engagement_id, result.stopped_sha256))
        return 0 if result.phase == "done" else 1
    except _CODED as error:
        kind = "refused" if isinstance(error, _REFUSED) else "aborted"
        limited = getattr(error, "reason", None) is LlmReason.PROVIDER_RATE_LIMITED
        hint = _resume_hint(engagement_id) if limited else ""  # the engagement lives: try later
        print(f"{kind}: {_code(error)}{hint}", file=sys.stderr)
    except KeyboardInterrupt:
        hint = _resume_hint(None if args.verify is not None else engagement_id)
        print(f"interrupted{hint}", file=sys.stderr)
    except Exception as error:
        print(f"aborted: unexpected_error (error record: {_record_error(error)})", file=sys.stderr)
    return 1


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
    discover = commands.add_parser(
        "discover",
        help="interview the owner about a request in the terminal (calls a model), "
        "or check an engagement offline (--verify)",
    )
    source = discover.add_mutually_exclusive_group(required=True)
    source.add_argument("request", nargs="?", help="a markdown file under demo/")
    source.add_argument("--resume", metavar="ID", help="resume an engagement")
    source.add_argument("--verify", metavar="ID", help="check an engagement offline: no model call")
    # no `type=`: argparse would echo a bad value
    discover.add_argument(
        "--head", metavar="SEQ:HASH", help="with --verify: a head printed earlier to check"
    )
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "discover":
        if args.head is not None and args.verify is None:  # else a resume would look checked
            discover.error("--head goes with --verify only")
        return _discover(args)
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
