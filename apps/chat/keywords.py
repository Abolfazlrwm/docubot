"""Pick the words of a query that can identify a passage."""

import re
import string

from apps.documents.spelling import fold_spelling

_ENGLISH = """
a about above after again against all also am an and any are aren as at be because been before
being below between both but by can cannot could couldn d did didn do does doesn doing don down
during each either few for from further had hadn has hasn have haven having he her here hers him
his how i if in into is isn it its itself just ll m many may me might mine more most much must my
no nor not now of off on once only or other our ours out over own re s same shall she should
shouldn so some such t than that the their theirs them then there these they this those through
to too under until up us ve very was wasn we were weren what when where whether which while who
whom whose why will with won would wouldn yet you your yours
"""
# Fragments such as the plural suffix are separate words once the joiner is a space.
_PERSIAN = """
و در به از که این آن را با برای یا هم نیز تا بر اگر چه چرا چطور چگونه کجا کی کدام چند چقدر آیا
می نمی ها های هایی ای ام ات اش مان تان شان اند ایم اید من تو او ما شما آنها آنان ایشان
خود خودم خودش خودمان خودتان خودشان همین همان چنین چنان اینکه آنکه یک هر همه هیچ چیز چیزی کسی کسانی
ولی اما پس بعد قبل پیش روی زیر بین میان بالای کنار بدون جز غیر دیگر باید نباید شاید
توان توانم تواند توانیم توانید توانند بتوانم بتواند بتوانیم بتوانید بتوانند
است هست هستم هستند هستیم هستید نیست نیستند باشد باشند باشم باشیم باشید نباشد
بود بودم بودند بوده بودن نبود شود شوند شوم شویم شوید بشود شد شدم شدند شده شدن نشود نشده
کند کنند کنم کنیم کنید بکنم بکنیم کرد کردم کردند کرده کردن نکند نکنم نکنیم
دارد دارم دارند داریم دارید داشت داشته داشتن داشتند ندارد ندارم ندارند نداریم ندارید نداشته
دهد دهند دهم دهیم دهید بدهم بدهیم داد داده دادن وقتی هنگامی چون زیرا بلکه فقط تنها
خیلی بسیار بیشتر کمتر حتی مثل مانند طور جای ضمن
"""
_STOP_WORDS = frozenset(fold_spelling(_ENGLISH + _PERSIAN).split())
_BREAKS = re.compile("[\\s'\N{RIGHT SINGLE QUOTATION MARK}]+")
_PUNCTUATION = string.punctuation + (
    "،؛؟«»…\N{EN DASH}\N{EM DASH}\N{LEFT SINGLE QUOTATION MARK}"
    "\N{LEFT DOUBLE QUOTATION MARK}\N{RIGHT DOUBLE QUOTATION MARK}"
)


def content_words(query: str) -> list[str]:
    """Return each word once, in order, without stop words or outer punctuation."""
    words = (word.strip(_PUNCTUATION) for word in _BREAKS.split(fold_spelling(query).lower()))
    return list(dict.fromkeys(word for word in words if word and word not in _STOP_WORDS))
