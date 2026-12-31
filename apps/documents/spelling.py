"""One spelling for the keyword index and its queries."""

from django.db.models import F, Func, TextField, Value

# The replacements Lucene's PersianAnalyzer makes, plus waw with hamza.
_LETTERS = {
    # Suffixes follow this joiner. As a space it lets a word match its longer forms.
    "\N{ZERO WIDTH NON-JOINER}": " ",
    "\N{ARABIC LETTER YEH}": "\N{ARABIC LETTER FARSI YEH}",
    "\N{ARABIC LETTER ALEF MAKSURA}": "\N{ARABIC LETTER FARSI YEH}",
    "\N{ARABIC LETTER YEH BARREE}": "\N{ARABIC LETTER FARSI YEH}",
    "\N{ARABIC LETTER KAF}": "\N{ARABIC LETTER KEHEH}",
    "\N{ARABIC LETTER TEH MARBUTA}": "\N{ARABIC LETTER HEH}",
    "\N{ARABIC LETTER HEH WITH YEH ABOVE}": "\N{ARABIC LETTER HEH}",
    "\N{ARABIC LETTER HEH GOAL}": "\N{ARABIC LETTER HEH}",
    "\N{ARABIC LETTER ALEF WITH MADDA ABOVE}": "\N{ARABIC LETTER ALEF}",
    "\N{ARABIC LETTER ALEF WITH HAMZA ABOVE}": "\N{ARABIC LETTER ALEF}",
    "\N{ARABIC LETTER ALEF WITH HAMZA BELOW}": "\N{ARABIC LETTER ALEF}",
    "\N{ARABIC LETTER WAW WITH HAMZA ABOVE}": "\N{ARABIC LETTER WAW}",
}
_DIGITS = {chr(zero + n): str(n) for zero in (0x0660, 0x06F0) for n in range(10)}
# Tatweel, then fathatan through hamza above.
_MARKS = "\N{ARABIC TATWEEL}" + "".join(map(chr, range(0x064B, 0x0655)))

_VARIANTS = "".join([*_LETTERS, *_DIGITS])
_FOLDED = "".join([*_LETTERS.values(), *_DIGITS.values()])
_TABLE = str.maketrans(_VARIANTS, _FOLDED, _MARKS)


def fold_spelling(text: str) -> str:
    return text.translate(_TABLE)


def folded(field: str) -> Func:
    """The same folding in SQL. translate() deletes characters without a counterpart."""
    return Func(
        F(field),
        Value(_VARIANTS + _MARKS),
        Value(_FOLDED),
        function="translate",
        output_field=TextField(),
    )
