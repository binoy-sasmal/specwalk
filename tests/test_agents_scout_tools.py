"""The scout's deterministic tools (T2, #133; ADR 0054): BM25 search, capped previews and reads,
and the rendered-locator map. Synthetic text only; no model is called."""

import re
from types import SimpleNamespace

import pytest
from support_agents import CORPUS, hostile_corpus

from specwalk.agents import scout_tools
from specwalk.agents.errors import AgentAborted
from specwalk.agents.scout_tools import LOCATOR_MAX, PREVIEW, READ_MAX, TRUNCATED, ScoutTools
from specwalk.rag.config import RagAborted
from specwalk.rag.prompts import escape_locator


def tools_over(files: dict[str, str]) -> ScoutTools:
    return ScoutTools.build(hostile_corpus(files))


def test_search_is_bm25_ordered_top5_and_deterministic():
    tools = ScoutTools.build(CORPUS)
    hits = tools.search("quietHours")
    assert hits == ScoutTools.build(CORPUS).search("quietHours")  # a second build: equal
    assert hits == tools.search("quietHours")
    assert len(hits) <= 5
    assert tools.doc(hits[0][0]) == "docs/options.md"
    # both blocks that hold the word (the table and the quietHours section) are in the top 5
    assert sum("quietHours" in text for _, text in hits) == 2


def test_search_with_no_matching_token_returns_nothing():
    assert ScoutTools.build(CORPUS).search("zzzq") == []


def test_previews_are_cut_at_their_cap():
    x, y = "x" * PREVIEW, "y" * (PREVIEW + 1)  # no heading: the block is the paragraph
    tools = tools_over({"a.md": f"{x}\n", "b.md": f"{y}\n"})
    assert [text for _, text in tools.search(x)] == [x]  # the control: the cap comes back whole
    assert [text for _, text in tools.search(y)] == ["y" * PREVIEW + TRUNCATED]


def test_reads_are_cut_at_their_cap():
    # one paragraph longer than max_chars stays one chunk, so a read can reach the cap
    z, w = "z" * READ_MAX, "w" * (READ_MAX + 1)
    tools = tools_over({"a.md": f"{z}\n", "b.md": f"{w}\n"})
    ((za, _),) = tools.search(z)
    ((wb, _),) = tools.search(w)
    assert tools.block(za) == (za, z)
    assert tools.block(wb) == (wb, "w" * READ_MAX + TRUNCATED)


def test_documents_are_sorted_with_block_counts():
    tools = ScoutTools.build(CORPUS)
    documents = tools.documents()
    assert [d for d, _ in documents] == sorted(d for d, _ in documents) == sorted(CORPUS.files)
    for document, count in documents:
        assert count == sum(1 for c in tools.index.chunks if c.doc == document) > 0
    assert tools.totals() == (len(documents), len(tools.index.chunks))


def test_a_rendered_locator_and_its_raw_form_both_map_back():
    tools = tools_over({"a.md": '# Use "a" & <b>\n\nbody text here\n'})
    ((raw, _),) = tools.search("body")
    rendered = escape_locator(raw)
    assert rendered != raw and "&amp;" in rendered and "&lt;b&gt;" in rendered
    assert tools.rendered(raw) == rendered
    assert tools.raw(rendered) == raw  # the control
    assert tools.raw(raw) == raw  # a model copies `&gt;` as `>` (ADR 0071)
    assert tools.raw(raw + "x") is None and tools.raw(raw[:-1]) is None
    assert tools.raw(rendered + "x") is None and tools.raw(rendered[:-1]) is None
    assert tools.raw("documents") is None and tools.raw("a.md") is None


def test_a_locator_with_nothing_to_escape_is_its_own_rendered_form():
    tools = tools_over({"a.md": "# Title\n\nbody\n"})  # a trail of two headings holds " > "
    ((raw, _),) = tools.search("body")
    assert tools.rendered(raw) == raw and tools.raw(raw) == raw


def test_locators_are_unique_over_the_corpus_and_the_build_fails_closed_if_not():
    tools = ScoutTools.build(CORPUS)
    assert len({c.locator for c in tools.index.chunks}) == len(tools.index.chunks)
    clean = scout_tools.locator_maps(tools.index.chunks)
    assert len(clean[0]) == len(clean[1]) == len(tools.index.chunks)  # the control
    with pytest.raises(AgentAborted) as caught:
        scout_tools.locator_maps((*tools.index.chunks, tools.index.chunks[0]))
    assert str(caught.value) == "scout_index_invalid:locator_not_unique"


def test_a_raw_locator_that_reads_as_another_blocks_rendered_one_fails_the_build():
    named = [SimpleNamespace(locator=text) for text in ("a.md#x > y", "a.md#x &gt; y")]
    pair: tuple = tuple(named)  # only the locator is read
    with pytest.raises(AgentAborted) as caught:
        scout_tools.locator_maps(pair)
    assert str(caught.value) == "scout_index_invalid:locator_not_unique"
    assert len(scout_tools.locator_maps(pair[:1])[0]) == 1  # the control: each alone is fine
    assert len(scout_tools.locator_maps(pair[1:])[0]) == 1


def long_locator_tools(length: int) -> ScoutTools:
    probe = tools_over({"a.md": "# h\n\nbody\n"}).index.chunks[0].locator  # "a.md#h#b0:L1-L3"
    return tools_over({"a.md": f"# {'h' * (length - len(probe) + 1)}\n\nbody\n"})


def test_a_locator_at_the_cap_passes_and_one_over_aborts_without_truncating():
    ((raw, _),) = long_locator_tools(LOCATOR_MAX).search("body")
    assert len(raw) == LOCATOR_MAX  # the control, and never cut
    with pytest.raises(AgentAborted) as caught:
        long_locator_tools(LOCATOR_MAX + 1)
    assert str(caught.value) == "scout_index_invalid:locator_too_long"


def test_a_locator_whose_rendered_form_is_over_the_cap_aborts():
    probe = tools_over({"a.md": "# &\n\nbody\n"}).index.chunks[0].locator
    heading = "&" * (LOCATOR_MAX - len(probe) + 1)  # the raw locator fits; "&amp;" does not
    with pytest.raises(AgentAborted) as caught:
        tools_over({"a.md": f"# {heading}\n\nbody\n"})
    assert str(caught.value) == "scout_index_invalid:locator_too_long"


def test_a_corpus_that_makes_no_chunk_aborts_with_the_rag_code():
    with pytest.raises(RagAborted) as caught:
        tools_over({"a.md": "   \n"})
    assert str(caught.value) == "index_empty"


def test_no_public_name_starts_with_a_prefix_the_read_rule_flags():
    names = [n for n in dir(ScoutTools) + dir(scout_tools) if not n.startswith("_")]
    assert not [n for n in names if re.match(r"(read|load|copy)", n)]


def test_same_search_compares_the_words_bm25_uses():
    tools = ScoutTools.build(CORPUS)
    for one, other in (
        ("failed job retried", "Retried, JOB failed!"),
        ("quietHours", "QUIETHOURS quietHours?"),
    ):
        assert scout_tools.same_search(one, other)
        hits = [locator for locator, _ in tools.search(one)]
        assert hits and hits == [locator for locator, _ in tools.search(other)]
    assert scout_tools.same_search("???", "!!!")  # no word at all: both find nothing
    assert not scout_tools.same_search("quiet hours", "quiet hour")
    assert not scout_tools.same_search("a b", "a")
