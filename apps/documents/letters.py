"""Letters as people type them, for text that stores how they are drawn. No Django imports."""

from unicodedata import name, normalize

TATWEEL = "\N{ARABIC TATWEEL}"
# These only set the direction of the text around them.
DIRECTION_MARKS = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"

# Unicode has a code point for every joined form of a Persian letter and for ligatures such as
# "fi". PDF files are full of them. Queries are not.
_FORMS = {
    form: normalize("NFKC", form).replace(TATWEEL, "").strip()
    for form in map(chr, (*range(0xFB00, 0xFE00), *range(0xFE70, 0xFEFD)))
}
_LETTERS = str.maketrans(_FORMS | dict.fromkeys(TATWEEL + DIRECTION_MARKS, ""))

# Letters that connect to the next one, letters that connect to the one before, and ligatures.
JOINS_NEXT = frozenset(letter for form, letter in _FORMS.items() if "INITIAL" in name(form, ""))
JOINS_PREVIOUS = frozenset(letter for form, letter in _FORMS.items() if "FINAL" in name(form, ""))
LIGATURES = frozenset(letters for letters in _FORMS.values() if len(letters) > 1)


def plain_letters(text: str) -> str:
    """Replace drawn forms by letters. Drop direction marks and the strokes that stretch a word."""
    return text.translate(_LETTERS)
