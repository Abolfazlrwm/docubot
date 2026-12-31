"""Read the text of a PDF with PDFium.

A PDF stores drawn glyphs and where they are. PDFium turns Latin lines into text well. In Persian
and Arabic lines it misplaces numbers, Latin words and brackets, and the zero-width joiner is
lost. Pages with these scripts are rebuilt here from the positions of the glyphs.

extraction.py runs this module as a separate process.
"""

import ctypes
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import pairwise
from unicodedata import bidirectional, combining, normalize

import pypdfium2 as pdfium
from pypdfium2 import raw

from apps.documents.letters import JOINS_NEXT, JOINS_PREVIOUS, LIGATURES, plain_letters

MEMORY_LIMIT = 1024**3
JOINER = "\N{ZERO WIDTH NON-JOINER}"

# Distances relative to the font size.
WORD_GAP = 0.12
COLUMN_GAP = 1.0
OVERLAP = 0.01

_RTL_LETTER = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")
_LATIN_LETTER = re.compile("[A-Za-z]")

# The kind of each glyph decides the reading order: R and L are letters, D digits, C and F signs
# inside a number, P percent signs, E other signs, S spaces, W the gap between columns, N the rest.
_KINDS = {"R": "R", "AL": "R", "L": "L", "EN": "D", "AN": "D", "ES": "E", "ET": "E", "CS": "E"}
# Latin words with the numbers between or after them, or a number. Both read from the left. A
# space before a stop, as in "Go :3", means that the words around it do not.
_LEFT_TO_RIGHT = re.compile("(?:D[CD]*)?L(?:(?:(?!SC[^S])[^RW])*[LD])?[CEFP]*|D(?:[CFS]?D)*P?")
_RIGHT_TO_LEFT = re.compile("R(?:[^LW]*R)?")
_FIRST_LETTER = re.compile("(?:^|[SW])[^LRSW]*([LR])")

# Files store a mirrored bracket as it was typed or as it is drawn. The word beside it tells.
_TURNED_AWAY = re.compile(r"(?<!\S)[)\]}»](?=\S)|(?<=\S)[(\[{«](?=[\s.,:;!?،؛؟]|$)")
_MIRROR = str.maketrans("()[]{}«»", ")(][}{»«")


@dataclass(slots=True)
class Glyph:
    text: str
    turn: int  # 0 for level text, 1 if it runs up the page and -1 if it runs down
    start: float
    baseline: float
    size: float
    left: float
    right: float
    ink_left: float
    ink_right: float

    @property
    def shape(self) -> tuple[str, float]:
        return self.text, round((self.ink_right - self.ink_left) / self.size, 2)


def read_pages(data: bytes) -> list[str]:
    with pdfium.PdfDocument(data) as document:
        if raw.FPDF_GetSecurityHandlerRevision(document) >= 0:
            raise pdfium.PdfiumError("Encrypted", err_code=raw.FPDF_ERR_PASSWORD)
        reader = _LineReader(from_word="Word" in document.get_metadata_value("Creator"))
        return [_read_page(page, reader) for page in document]


def _read_page(page: pdfium.PdfPage, reader: "_LineReader") -> str:
    text_page = page.get_textpage()
    text = text_page.get_text_bounded()
    rtl = len(_RTL_LETTER.findall(text))
    if not rtl:
        return text.replace("\x02", "")  # PDFium's mark for a word broken at the end of a line
    rows = _rows(_glyphs(text_page))
    return reader.read(rows, mostly_rtl=rtl > len(_LATIN_LETTER.findall(text)))


def _glyphs(text_page: pdfium.PdfTextPage) -> Iterator[Glyph]:
    """Yield the glyphs in PDFium's order, which follows the lines and columns of the page."""
    handle = text_page.raw
    x, y = ctypes.c_double(), ctypes.c_double()
    ink = [ctypes.c_double() for _ in range(4)]  # left, right, bottom, top
    box, matrix = raw.FS_RECTF(), raw.FS_MATRIX()
    glyph = None
    for index in range(text_page.count_chars()):
        char = chr(raw.FPDFText_GetUnicode(handle, index))
        raw.FPDFText_GetLooseCharBox(handle, index, box)
        if char == "\0" or (char.isspace() and box.left == box.right):
            continue  # a glyph without a letter, or a space that PDFium added
        raw.FPDFText_GetCharOrigin(handle, index, x, y)
        raw.FPDFText_GetCharBox(handle, index, *ink)
        raw.FPDFText_GetMatrix(handle, index, matrix)
        ink_left, ink_right, bottom, top = (value.value for value in ink)
        if abs(matrix.a) >= abs(matrix.b):
            turn, start, baseline = 0, x.value, y.value
            left, right = box.left, box.right
        else:
            turn = 1 if matrix.b > 0 else -1
            start, baseline = turn * y.value, -turn * x.value
            left, right = sorted((turn * box.bottom, turn * box.top))
            ink_left, ink_right = sorted((turn * bottom, turn * top))
        same_place = glyph and (glyph.turn, glyph.start, glyph.baseline) == (turn, start, baseline)
        if same_place and not char.isspace():
            # One glyph for several letters. Each can have a part of the box.
            glyph.text += char
            glyph.left, glyph.right = min(glyph.left, left), max(glyph.right, right)
            glyph.ink_left = min(glyph.ink_left, ink_left)
            glyph.ink_right = max(glyph.ink_right, ink_right)
            continue
        if glyph:
            yield _spelled(glyph)
        size = raw.FPDFText_GetFontSize(handle, index) * (matrix.c**2 + matrix.d**2) ** 0.5
        # The box can be the bare outline. The start of the glyph adds the margin.
        left, right = min(left, start), max(right, start)
        glyph = Glyph(char, turn, start, baseline, size or 1.0, left, right, ink_left, ink_right)
    if glyph:
        yield _spelled(glyph)


def _spelled(glyph: Glyph) -> Glyph:
    # A joiner that shares a glyph with a letter can be on either side of it. The gap tells.
    text = normalize("NFC", plain_letters(glyph.text.strip(JOINER) or glyph.text))
    if len(text) > 1 and _RTL_LETTER.match(text):
        # PDFium spells the letters of a ligature backwards, unless the file has its code point.
        # A vowel mark that comes first gives the others away.
        in_order = text in LIGATURES or combining(text[-1])
        if combining(text[0]) or not in_order:
            text = text[::-1]
    glyph.text = text
    return glyph


def _rows(glyphs: Iterable[Glyph]) -> list[list[Glyph]]:
    """Split the glyphs into lines, each ordered from left to right."""
    rows: list[list[Glyph]] = []
    for glyph in glyphs:
        last = rows[-1][-1] if rows else None
        if (
            last
            and last.turn == glyph.turn
            and abs(last.baseline - glyph.baseline) < max(last.size, glyph.size) / 2
        ):
            rows[-1].append(glyph)
        else:
            rows.append([glyph])
    for row in rows:
        row.sort(key=lambda glyph: glyph.left + glyph.right)
    return [_with_marks(row) for row in rows]


def _with_marks(row: list[Glyph]) -> list[Glyph]:
    """Write each vowel mark after the letter it is drawn on."""
    marks = [glyph for glyph in row if glyph.text and combining(glyph.text[0])]
    letters = [glyph for glyph in row if glyph.text[:1] in JOINS_PREVIOUS]
    if not marks or not letters:
        return row
    for mark in marks:
        middle = mark.left + mark.right
        letter = min(letters, key=lambda glyph: abs(glyph.left + glyph.right - middle))
        letter.text += mark.text
    return [glyph for glyph in row if not (glyph.text and combining(glyph.text[0]))]


def _apart(left: Glyph, right: Glyph) -> bool:
    gap = right.left - left.right > WORD_GAP * right.size
    return gap or left.text.isspace() or right.text.isspace()


def _touch(left: Glyph, right: Glyph) -> bool:
    return left.ink_right - right.ink_left > OVERLAP * right.size


class _LineReader:
    """Put the glyphs of Persian and Arabic lines into words and reading order."""

    def __init__(self, *, from_word: bool) -> None:
        self.kinds = dict.fromkeys(".,:", "C") | {"/": "F"} | dict.fromkeys("%٪", "P")
        if from_word:
            # Word draws 18/5 as 5/18 in a Persian line, and "Java, Go" with a Persian comma from
            # the right. Other tools draw both from the left.
            self.kinds |= {"/": "E", "،": "W"}
        self.word_ends: Counter = Counter()

    def read(self, rows: list[list[Glyph]], *, mostly_rtl: bool) -> str:
        for row in rows:
            self._learn_word_ends(row)
        return "\n".join(self._read_row(row, mostly_rtl) for row in rows)

    def _learn_word_ends(self, row: list[Glyph]) -> None:
        """Letters change shape at the end of a word. Those shapes get a positive count."""
        self.word_ends[row[0].shape] += 1
        for left, right in pairwise(row):
            other = bool(left.text) and left.text[0] not in JOINS_PREVIOUS
            self.word_ends[right.shape] += (other or _apart(left, right)) - _touch(left, right)

    def _joiners(self, row: list[Glyph]) -> set[int]:
        """Find the glyphs with a zero-width joiner between them and the letter on their left.

        The joiner itself is not drawn. Without it the two letters would touch, and the first
        one would not look like the last letter of a word.
        """
        found = set()
        touching = 0
        for index, (left, right) in enumerate(pairwise(row), 1):
            joined = right.text[-1:] in JOINS_NEXT and left.text[:1] in JOINS_PREVIOUS
            if not joined or _apart(left, right):
                continue
            if _touch(left, right):
                touching += 1
            elif self.word_ends[right.shape] > 0:
                found.add(index)
        # Some tools do not connect any letters. Their gaps say nothing.
        return found if len(found) < touching else set()

    def _read_row(self, row: list[Glyph], mostly_rtl: bool) -> str:
        joiners = self._joiners(row)
        parts, kinds = [], ""
        edge = row[0].left
        for index, glyph in enumerate(row):
            gap = (glyph.left - edge) / glyph.size
            edge = max(edge, glyph.right)
            if gap > WORD_GAP:
                parts.append(" ")
                kinds += "W" if gap > COLUMN_GAP else "S"
            elif index in joiners:
                parts.append(JOINER)
                kinds += "N"
            if glyph.text.isspace():
                parts.append(" ")
                kinds += "S"
            elif glyph.text:
                parts.append(glyph.text)
                kinds += self.kinds.get(glyph.text) or _KINDS.get(bidirectional(glyph.text[0]), "N")

        if _is_rtl("".join(_FIRST_LETTER.findall(kinds)), mostly_rtl):
            text = "".join(_from_the_right(parts, kinds))
            return _TURNED_AWAY.sub(lambda bracket: bracket[0].translate(_MIRROR), text)
        for match in _RIGHT_TO_LEFT.finditer(kinds):
            run = slice(*match.span())
            parts[run] = _from_the_right(parts[run], match[0])
        return "".join(parts)


def _is_rtl(words: str, mostly_rtl: bool) -> bool:
    """Tell the direction of a line from the script of its words, such as "RRLR"."""
    if not mostly_rtl:
        return words.count("R") >= max(words.count("L"), 1)
    # A Persian sentence can be full of Latin names, but one that is not starts and ends with one.
    weight = 1 if words[:1] == words[-1:] == "L" else 4
    return words.count("R") * weight >= words.count("L")


def _from_the_right(parts: list[str], kinds: str) -> list[str]:
    """Reverse the parts, but keep Latin words and numbers as they are."""
    parts = parts[:]
    for match in _LEFT_TO_RIGHT.finditer(kinds):
        run = slice(*match.span())
        parts[run] = parts[run][::-1]
    return parts[::-1]


def main() -> None:
    import resource  # only on the systems the containers run

    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
    try:
        result = {"pages": read_pages(sys.stdin.buffer.read())}
    except pdfium.PdfiumError as exc:
        if exc.err_code != raw.FPDF_ERR_PASSWORD:
            sys.exit(1)
        result = {"error": "The PDF is encrypted and cannot be read."}
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main()
