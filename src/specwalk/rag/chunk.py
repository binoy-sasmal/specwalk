"""Markdown to chunks with block locators (plan sections 7 and 8): document, heading trail, block
and line range, so evidence leads back to the exact cited region."""

import re
from dataclasses import dataclass

PARSER = "markdown-atx-v1"  # parser identity: ATX headings and code fences, no other syntax
_CHUNKER = "md-heading-v1"
_HEADING = re.compile(r" {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*")
# A backtick fence's info string holds no backtick (CommonMark): "```x``` y" is inline code.
_FENCE = re.compile(r" {0,3}(?:(`{3,})[^`]*|(~{3,}).*)")


@dataclass(frozen=True)
class Chunk:
    doc: str
    headings: tuple[str, ...]
    block: int  # order within the document, from 0
    start: int  # first line, from 1
    end: int  # last line, inclusive
    text: str

    @property
    def locator(self) -> str:
        return f"{self.doc}#{' > '.join(self.headings)}#b{self.block}:L{self.start}-L{self.end}"


def _lines(text: str) -> list[str]:
    """Split on LF and CRLF only, as editors and git count lines (not str.splitlines)."""
    lines = re.split(r"\r?\n", text)
    return lines[:-1] if lines[-1] == "" else lines


def chunker_identity(max_chars: int) -> str:
    return f"{_CHUNKER}:max_chars={max_chars}"


def _sections(text: str) -> list[tuple[tuple[str, ...], list[tuple[int, str, bool]]]]:
    """(heading trail, [(line number, line, may split here)]) per heading section."""
    sections: list[tuple[tuple[str, ...], list[tuple[int, str, bool]]]] = [((), [])]
    trail: list[tuple[int, str]] = []
    fence = ""
    for number, line in enumerate(_lines(text), 1):
        opener = _FENCE.fullmatch(line)
        if fence:
            stripped = line.strip()
            if stripped.startswith(fence) and set(stripped) == {fence[0]}:
                fence = ""
        elif opener:
            fence = opener.group(1) or opener.group(2)
        elif heading := _HEADING.fullmatch(line):
            level = len(heading.group(1))
            trail = [t for t in trail if t[0] < level] + [(level, (heading.group(2) or "").strip())]
            sections.append((tuple(t[1] for t in trail), []))
        sections[-1][1].append((number, line, not fence and not line.strip()))
    return sections


def chunk_markdown(doc: str, text: str, max_chars: int) -> list[Chunk]:
    """Heading sections, split at blank lines outside fences when longer than `max_chars`.

    A single paragraph, table or fence longer than `max_chars` stays whole.
    """
    lines = _lines(text)
    chunks: list[Chunk] = []
    for headings, section in _sections(text):
        paragraphs: list[list[int]] = [[]]
        for number, _, breakable in section:
            if breakable:
                paragraphs.append([])
            else:
                paragraphs[-1].append(number)
        groups: list[tuple[int, int]] = []
        for paragraph in filter(None, paragraphs):
            start, end = paragraph[0], paragraph[-1]
            if groups and len("\n".join(lines[groups[-1][0] - 1 : end])) <= max_chars:
                groups[-1] = (groups[-1][0], end)
            else:
                groups.append((start, end))
        for start, end in groups:
            body = "\n".join(lines[start - 1 : end])
            if body.strip():
                chunks.append(Chunk(doc, headings, len(chunks), start, end, body))
    return chunks
