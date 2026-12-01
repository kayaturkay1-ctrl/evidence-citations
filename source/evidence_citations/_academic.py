"""Recognize explicitly labelled, consecutive academic years, not amounts/IDs."""
import re


_YEAR_LABEL = r'(?:akademik\s+yil(?:i)?|egitim(?:[\s\-–—‐‑]+ogretim)?\s+yili|academic\s+(?:year|session)|annee\s+(?:universitaire|academique|scolaire)|periode\s+universitaire(?:\s*/\s*year)?)'


def academic_year_value(text, fold):
    """A complete year value with optional labels, never arbitrary qualifiers."""
    value = fold(text).strip().rstrip('.!?').strip()
    value = re.sub(r'\b((?:akademik|egitim(?:[\s\-–—‐‑]+ogretim)?)\s+yili)dir$', r'\1', value)
    pattern = (r'(?:' + _YEAR_LABEL + r'\s+)?(19\d{2}|20\d{2}|21\d{2})'
               r'\s*[-–—/]\s*(19\d{2}|20\d{2}|21\d{2})(?:\s+' + _YEAR_LABEL + r')?')
    match = re.fullmatch(pattern, value)
    if match is None or int(match[2]) != int(match[1]) + 1:
        return None
    return match[1], match[2]


def compact_field_row(text, normalize):
    """Split a small allowlist of complete labels without altering raw offsets."""
    labels = {
        'annee universitaire', 'annee academique', 'annee scolaire',
        'periode universitaire', 'periode universitaire year',
        'academic year', 'academic session', 'akademik yil', 'akademik yili',
        'egitim yili', 'egitim ogretim yili', 'kayit donemi', 'kayit yili',
        'formation', 'programme', 'program', 'field of study',
        'domaine d etudes', 'kayitli alan', 'kayitli bolum', 'kayitli program',
        'ogrenim alani', 'egitim alani',
    }
    words = list(re.finditer(r'\S+', text))
    for word in reversed(words[:5]):
        label, value = text[:word.end()], text[word.end():].strip()
        if value and normalize(label) in labels:
            return label, value
    return None


def academic_year_facts(text, fold):
    pattern = r'(?<![\w/])(19\d{2}|20\d{2}|21\d{2})\s*[-–—/]\s*(19\d{2}|20\d{2}|21\d{2})(?![\w/])'
    prefix = r'\b(?:' + _YEAR_LABEL + r'|kayit\s+(?:donemi|yili)|registration\s+(?:year|period))\s*[:\-]?\s*$'
    suffix = r'^\s*(?:(?:akademik|egitim(?:[\s\-–—‐‑]+ogretim)?)\s+)?(?:yil(?:i|inda|inin|ina)?|academic\s+year)\b'
    facts = []
    for match in re.finditer(pattern, text):
        first, second = map(int, match.groups())
        if second != first + 1:
            continue
        before = fold(text[max(0, match.start()-80):match.start()])
        after = fold(text[match.end():match.end()+60])
        semester = re.search(r'^\s*(?:guz|bahar)(?:\s+(?:donemi|yariyili|yariyilinda))?\b|^\s*(?:fall|spring)\s+(?:semester|term)\b', after)
        enrollment = re.search(r'\b(?:enrolled for the year|inscrit pour la periode universitaire)\s*$', before)
        exchange = re.search(r'\b(?:exchange student|etudiant en echange)\s*$', before)
        if not (re.search(prefix, before) or re.search(suffix, after) or semester or exchange or enrollment):
            continue
        facts.append(dict(value=f'{first}/{second}', unit='academic_year', role='academic_year',
                          entity=None, qualifier='exact', period=None, start=match.start(), end=match.end()))
    return facts
