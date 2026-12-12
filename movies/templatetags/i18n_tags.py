from django import template
from movies import i18n

register = template.Library()

@register.filter(name='t')
def translate_key(key: str, lang: str = "PL") -> str:
    """Translate string key based on active language (PL/EN)."""
    return i18n.t(key, lang)


@register.filter(name='genre')
def genre_label(genre, lang: str = "PL") -> str:
    return i18n.genre_name(str(genre), lang)


@register.filter(name='noemoji')
def strip_leading_emoji(text) -> str:
    """Drop leading emoji/symbols (an icon is rendered next to the label already)."""
    text = str(text)
    i = 0
    while i < len(text) and not (text[i].isalnum() or text[i] in "([\"'"):
        i += 1
    return text[i:]
