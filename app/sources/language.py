"""Language and Quebec heuristics shared by the store sources (Judge.me, Amazon)."""

import re

from app.models import Review

_QUEBEC = re.compile(r"qu[eé]bec|\bqc\b", re.IGNORECASE)
_WORD = re.compile(r"[a-zà-ÿ'’]+")
_FRENCH_WORDS = frozenset(
    {
        "le",
        "la",
        "les",
        "un",
        "une",
        "des",
        "du",
        "de",
        "et",
        "est",
        "très",
        "pas",
        "pour",
        "que",
        "qui",
        "dans",
        "avec",
        "sur",
        "au",
        "aux",
        "ce",
        "cette",
        "ces",
        "il",
        "elle",
        "ils",
        "je",
        "nous",
        "vous",
        "mais",
        "ou",
        "où",
        "produit",
        "facile",
        "bon",
        "bien",
        "j'ai",
        "c'est",
        "qualité",
        "montage",
        "livraison",
    }
)
_ENGLISH_WORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "is",
        "are",
        "was",
        "very",
        "not",
        "for",
        "that",
        "this",
        "with",
        "on",
        "it",
        "of",
        "to",
        "in",
        "but",
        "my",
        "i",
        "we",
        "you",
        "great",
        "good",
        "easy",
        "product",
        "quality",
    }
)


def guess_language(text: str) -> str | None:
    """Tiny heuristic: French vs English stopword counts; None when there is no signal."""
    words = [w.replace("’", "'") for w in _WORD.findall(text.lower())]
    french = sum(word in _FRENCH_WORDS for word in words)
    english = sum(word in _ENGLISH_WORDS for word in words)
    if french == english == 0:
        return None
    return "fr" if french > english else "en"


def is_quebec(review: Review) -> bool:
    """Quebec circle rule: French (language field or guess) or a Quebec/QC location."""
    return (review.language or "").startswith("fr") or bool(
        _QUEBEC.search(review.author_country or "")
    )
