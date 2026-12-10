"""`python -m specwalk.rag corpus-build`: the owner fetches the frozen corpus, which contacts
renovatebot/renovate. The console shows fixed text, the commit ID and a file count only."""

import argparse
import sys

from specwalk.rag import sources
from specwalk.rag.corpus_build import build_corpus
from specwalk.rag.sources import SourceAborted, SourceRefused, read_corpus


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m specwalk.rag")
    parser.add_argument("command", choices=["corpus-build"])
    parser.parse_args(argv)
    try:
        build_corpus()
        count = len(read_corpus())
    except SourceRefused as refusal:
        print(f"refused: {refusal.reason.value}", file=sys.stderr)
        return 1
    except SourceAborted as abort:
        print(f"aborted: {abort.reason.value}", file=sys.stderr)
        return 1
    except (Exception, KeyboardInterrupt) as error:  # no message: it may quote a path or text
        print(f"aborted: {type(error).__name__}", file=sys.stderr)
        return 1
    print(f"corpus {sources.CORPUS_SHA} variant {sources.CORPUS_VARIANT} markdown files {count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
