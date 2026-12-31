"""Splits files into chunks that follow the structure of the code."""
import re
from bisect import bisect_right
from dataclasses import dataclass

from langchain_text_splitters import Language, RecursiveCharacterTextSplitter

from app.services.parser import Parsed

MAX_CHARS = 1800
_SPLIT_LANGUAGE = {
    "python": Language.PYTHON, "javascript": Language.JS, "typescript": Language.TS,
    "tsx": Language.TS, "java": Language.JAVA, "docs": Language.MARKDOWN,
}


@dataclass
class Piece:
    start: int
    end: int
    content: str
    symbol: int | None = None


def expand_identifiers(text: str) -> str:
    """`getUserName` / `get_user_name` -> also `get User Name`, so words are searchable."""
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", text))
    parts = set()
    for word in words:
        split = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", word)
        if len(split) > 1:
            parts.update(p.lower() for p in split if len(p) > 2)
    return " ".join(sorted(parts))


def _split(lines: list[str], start: int, end: int, language: str, symbol: int | None) -> list[Piece]:
    text = "\n".join(lines[start - 1 : end])
    if not text.strip():
        return []
    if len(text) <= MAX_CHARS:
        return [Piece(start, end, text, symbol)]
    options = dict(chunk_size=MAX_CHARS, chunk_overlap=0, add_start_index=True, strip_whitespace=False)
    kind = _SPLIT_LANGUAGE.get(language)
    splitter = (RecursiveCharacterTextSplitter.from_language(kind, **options) if kind
                else RecursiveCharacterTextSplitter(**options))
    newlines = [i for i, c in enumerate(text) if c == "\n"]
    pieces = []
    for doc in splitter.create_documents([text]):
        body, offset = doc.page_content, doc.metadata["start_index"]
        stripped = body.strip("\n")
        if not stripped.strip():
            continue
        offset += len(body) - len(body.lstrip("\n"))
        first = start + bisect_right(newlines, offset - 1)
        pieces.append(Piece(first, first + stripped.count("\n"), stripped, symbol))
    return pieces


def _with_comment(lines: list[str], start: int, floor: int, language: str) -> int:
    """Move a start line up over the comment that describes the code below it."""
    marks = ("#",) if language == "python" else ("//", "/*", "*")
    top = start
    # Some projects leave one blank line between a /** block */ and its function.
    if top - 2 >= floor and not lines[top - 2].strip() and lines[top - 3].strip().endswith("*/"):
        top -= 1
    while top - 1 >= floor and lines[top - 2].strip().startswith(marks):
        top -= 1
    return top


def chunk_file(text: str, language: str, parsed: Parsed) -> list[Piece]:
    lines = text.split("\n")
    if not parsed.symbols:
        return _split(lines, 1, len(lines), language, None)

    # Small classes stay whole. Otherwise each method is a chunk, and so is the class's own code.
    units: list[tuple[int, int, int]] = []
    children: dict[int | None, list[int]] = {}
    for i, s in enumerate(parsed.symbols):
        children.setdefault(s.parent, []).append(i)
    begin = [_with_comment(lines, s.start, parsed.symbols[s.parent].start + 1 if s.parent is not None else 1, language)
             for s in parsed.symbols]
    queue = list(children.get(None, []))
    while queue:
        i = queue.pop()
        s = parsed.symbols[i]
        size = sum(len(line) + 1 for line in lines[begin[i] - 1 : s.end])
        if s.kind in {"class", "interface", "enum"} and size > MAX_CHARS and children.get(i):
            cursor = begin[i]
            for child in sorted(children[i], key=lambda c: parsed.symbols[c].start):
                c = parsed.symbols[child]
                if begin[child] > cursor:
                    units.append((cursor, begin[child] - 1, i))
                cursor = max(cursor, c.end + 1)
                queue.append(child)
            if cursor <= s.end:
                units.append((cursor, s.end, i))
        else:
            units.append((begin[i], s.end, i))

    pieces: list[Piece] = []
    cursor = 1
    for start, end, symbol in sorted(units):
        if start > cursor:
            pieces += _split(lines, cursor, start - 1, language, None)
        start = max(start, cursor)
        if start <= end:
            pieces += _split(lines, start, end, language, symbol)
            cursor = end + 1
    if cursor <= len(lines):
        pieces += _split(lines, cursor, len(lines), language, None)
    # Lone braces and blank fragments carry no meaning.
    return [p for p in pieces if len(re.sub(r"[\W_]", "", p.content)) > 12]
