"""Match negation in original Unicode text, not accent-stripped identifiers.

In Turkish, YÖK (a named institution) is not the word 'yok' (absent).
Layout/surface normalization must not manufacture a negative proposition.
"""
import re
import unicodedata


def has_negation(text, pattern):
    pattern = pattern.replace('degil', 'de[ğg]il')
    return bool(re.search(pattern, unicodedata.normalize('NFKC', str(text)), re.I))
