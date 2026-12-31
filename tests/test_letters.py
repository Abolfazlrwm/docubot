import pytest

from apps.documents.letters import plain_letters


@pytest.mark.parametrize(
    ("drawn", "typed"),
    [
        ("\ufb90\ufe98\ufe8e\ufe8f", "کتاب"),
        ("\ufe91\ufe8e\ufefb", "بالا"),
        ("speci\ufb01c o\ufb03ce", "specific office"),
        ("کـــتاب", "کتاب"),
        ("\u202bکتاب\u200f\u202c", "کتاب"),
        ("m² ½ … کتاب\u200cها", "m² ½ … کتاب\u200cها"),
    ],
)
def test_text_is_spelled_with_typed_letters(drawn, typed):
    assert plain_letters(drawn) == typed
