import pytest

from apps.chat.keywords import content_words


@pytest.mark.parametrize(
    ("query", "words"),
    [
        ("What's the return deadline?", ["return", "deadline"]),
        ("Retry .spec.backoffLimit (then retry)!", ["retry", "spec.backofflimit"]),
        ("LUMA4827", ["luma4827"]),
        ("چطور می\u200cتوانم کتاب\u200cها را تمدید کنم؟", ["کتاب", "تمدید"]),
        ("«سؤال» دربارهٔ API", ["سوال", "درباره", "api"]),
        ("who is it — and why?", []),
    ],
)
def test_keeps_the_words_that_identify_a_passage(query, words):
    assert content_words(query) == words
