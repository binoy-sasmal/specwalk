"""Markdown chunks with block locators: document, heading trail, block and line range."""

from specwalk.paths import REPO_ROOT
from specwalk.rag.chunk import Chunk, chunk_markdown, chunker_identity
from specwalk.rag.sources import read_text

DOCS = REPO_ROOT / "tests" / "fixtures" / "synthetic" / "docs"


def by_heading(chunks: list[Chunk]) -> dict[tuple[str, ...], list[Chunk]]:
    found: dict[tuple[str, ...], list[Chunk]] = {}
    for chunk in chunks:
        found.setdefault(chunk.headings, []).append(chunk)
    return found


def test_sections_carry_their_heading_trail_and_lines():
    chunks = chunk_markdown("options.md", read_text(DOCS / "options.md"), max_chars=2000)
    quiet = by_heading(chunks)[("Job options", "quietHours")]
    assert len(quiet) == 1
    assert (quiet[0].start, quiet[0].end) == (11, 13)
    assert quiet[0].text.startswith("## quietHours\n")
    assert quiet[0].locator == "options.md#Job options > quietHours#b1:L11-L13"
    assert [c.block for c in chunks] == list(range(len(chunks)))


def test_a_hash_line_inside_a_code_fence_is_not_a_heading():
    text = read_text(DOCS / "getting-started.md")
    chunks = by_heading(chunk_markdown("getting-started.md", text, max_chars=2000))
    install = chunks[("Getting started with Lanternfile", "Install")]
    assert "# creates lantern.toml" in install[0].text
    assert not any("creates lantern.toml" in h[-1] for h in chunks if h)


def test_the_trail_pops_back_to_the_parent_level():
    text = "# Top\n\n## One\n\n### Deep\n\nx\n\n## Two\n\ny\n"
    trails = [c.headings for c in chunk_markdown("d.md", text, max_chars=2000)]
    assert trails == [("Top",), ("Top", "One"), ("Top", "One", "Deep"), ("Top", "Two")]


def test_text_before_the_first_heading_has_an_empty_trail():
    chunks = chunk_markdown("d.md", "preface\n\n# Title\nbody\n", max_chars=2000)
    assert [(c.headings, c.start, c.end) for c in chunks] == [((), 1, 1), (("Title",), 3, 4)]


def test_long_sections_split_at_blank_lines_with_exact_ranges():
    text = "# T\n\n" + "aaaa\n\n" + "bbbb\nbbbb\n\n" + "cccc\n"
    chunks = chunk_markdown("d.md", text, max_chars=12)
    assert [(c.start, c.end, c.text) for c in chunks] == [
        (1, 3, "# T\n\naaaa"),
        (5, 6, "bbbb\nbbbb"),
        (8, 8, "cccc"),
    ]


def test_tables_and_fences_are_never_split():
    table = "| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n"
    fence = "~~~~\nline one\n\n```\nstill inside\n~~~~\n"
    chunks = chunk_markdown("d.md", "# T\n\n" + table + "\n" + fence, max_chars=5)
    assert [c.text for c in chunks] == ["# T", table.rstrip("\n"), fence.rstrip("\n")]


def test_heading_text_drops_closing_hashes():
    chunks = chunk_markdown("d.md", "## Closed ##\nx\n", max_chars=2000)
    assert chunks[0].headings == ("Closed",)


def test_blank_sections_make_no_chunk():
    assert chunk_markdown("d.md", "\n\n   \n", max_chars=2000) == []


def test_identity_names_the_parameters():
    assert chunker_identity(800) != chunker_identity(1200)
    assert "800" in chunker_identity(800)


def test_an_inline_code_span_starting_a_line_is_not_a_fence():
    chunks = chunk_markdown("d.md", "```foo``` is inline\n\n# Real heading\n\ntext\n", 2000)
    assert [c.headings for c in chunks] == [(), ("Real heading",)]


def test_a_real_backtick_fence_with_an_info_string_still_fences():
    chunks = chunk_markdown("d.md", "```json\n# not a heading\n```\n# Real\n", 2000)
    assert [c.headings for c in chunks] == [(), ("Real",)]


def test_line_numbers_count_newlines_only():
    odd = "\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"  # splitlines() breaks on all of these
    chunks = chunk_markdown("d.md", f"# T\n\nfirst{odd}line\r\n\n## U\n\nlast\n", 2000)
    assert [(c.headings, c.start, c.end) for c in chunks] == [
        (("T",), 1, 3),
        (("T", "U"), 5, 7),
    ]
    assert chunks[0].text == f"# T\n\nfirst{odd}line"
