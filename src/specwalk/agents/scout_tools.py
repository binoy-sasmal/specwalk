"""The scout's tools: `list_documents`, `search` and `read_block` over one corpus (ADR 0050 D4,
ADR 0054). Deterministic and read-only: no clock, randomness, network or file access. The corpus
arrives already gated, and every result is derived from it.

Locators leave here raw. A model sees the rendered form (`escape_locator`), and `raw` maps what it
cites back, or returns `None`. The raw form counts too: a model copies `&gt;` as `>` (ADR 0071)."""

from specwalk.agents.errors import AgentAborted, Reason
from specwalk.rag.chunk import Chunk
from specwalk.rag.config import Corpus, RagConfig
from specwalk.rag.prompts import escape_locator
from specwalk.rag.retrieve import FakeEmbedder, Index, tokens

# dense_weight 0 makes this BM25 only: `fuse` drops zero scores. The embedder is never a signal.
SCOUT_CONFIG = RagConfig(max_chars=800, retrieval_top_k=5, bm25_weight=1.0, dense_weight=0.0)
PREVIEW = 300  # characters of a block a search result shows
READ_MAX = 2000  # characters of a block a read shows
TRUNCATED = " [truncated]"
LOCATOR_MAX = 1000  # raw or rendered; state.py and scout.py hold the same number
EMBEDDER_DIM = 256


def _cut(text: str, cap: int) -> str:
    return text if len(text) <= cap else text[:cap] + TRUNCATED


def same_search(one: str, other: str) -> bool:
    """Two queries with the same words: BM25 reads a query as its set of words, so they score
    the same (up to rounding, which can swap near-ties)."""
    return set(tokens(one)) == set(tokens(other))


def locator_maps(chunks: tuple[Chunk, ...]) -> tuple[dict[str, Chunk], dict[str, str]]:
    """(raw locator -> chunk, rendered locator -> raw locator), or an abort: a locator is never
    truncated, and one that is too long or shared would make a citation ambiguous."""
    by_raw: dict[str, Chunk] = {}
    by_rendered: dict[str, str] = {}
    too_long = False
    for chunk in chunks:
        rendered = escape_locator(chunk.locator)
        too_long = too_long or max(len(chunk.locator), len(rendered)) > LOCATOR_MAX
        by_raw[chunk.locator] = chunk
        by_rendered[rendered] = chunk.locator
    if too_long:
        raise AgentAborted(Reason.SCOUT_INDEX_INVALID, "locator_too_long")
    # a raw locator equal to another block's rendered one would make a citation ambiguous
    shared = any(text in by_raw and text != raw for text, raw in by_rendered.items())
    if shared or not len(by_raw) == len(by_rendered) == len(chunks):
        raise AgentAborted(Reason.SCOUT_INDEX_INVALID, "locator_not_unique")
    return by_raw, by_rendered


class ScoutTools:
    def __init__(self, index: Index):
        self.index = index
        self._by_raw, self._by_rendered = locator_maps(index.chunks)
        self._hits: dict[str, list[tuple[str, str]]] = {}  # the tools are pure: safe to keep

    @classmethod
    def build(cls, corpus: Corpus) -> "ScoutTools":
        return cls(Index.build(corpus, SCOUT_CONFIG, FakeEmbedder(EMBEDDER_DIM)))

    def documents(self) -> list[tuple[str, int]]:
        """Each document with its block count, sorted by path."""
        counts: dict[str, int] = {}
        for chunk in self.index.chunks:
            counts[chunk.doc] = counts.get(chunk.doc, 0) + 1
        return sorted(counts.items())

    def search(self, query: str) -> list[tuple[str, str]]:
        """The best blocks for `query`, best first: (raw locator, text cut to the preview)."""
        if query not in self._hits:
            hits = self.index.search(query)
            self._hits[query] = [(h.chunk.locator, _cut(h.chunk.text, PREVIEW)) for h in hits]
        return self._hits[query]

    def block(self, raw: str) -> tuple[str, str]:
        """(raw locator, text cut to the read cap); a locator the index lacks is `event_malformed`:
        only a stored log can name one."""
        return raw, _cut(self._chunk(raw).text, READ_MAX)

    def doc(self, raw: str) -> str:
        return self._chunk(raw).doc

    def raw(self, cited: str) -> str | None:
        return self._by_rendered.get(cited, cited if cited in self._by_raw else None)

    def rendered(self, raw: str) -> str:
        return escape_locator(raw)

    def totals(self) -> tuple[int, int]:
        """(documents, blocks)."""
        return len(self.documents()), len(self.index.chunks)

    def version(self) -> str:
        """The tool contract, built from the caps in force."""
        top_k = self.index.config.retrieval_top_k
        return (
            f"scout-tools-v2:list_documents;search(top_k={top_k},preview={PREVIEW});"
            f"read_block(max={READ_MAX})"
        )

    def identity(self) -> dict[str, object]:
        """What the index was built from, read off the built index so it can't drift from it."""
        index = self.index
        return {
            "config": index.config.model_dump(mode="json"),
            "index": index.index_identity,
            "embedder": index.embedder_identity,
        }

    def _chunk(self, raw: str) -> Chunk:
        chunk = self._by_raw.get(raw)
        if chunk is None:
            raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
        return chunk
