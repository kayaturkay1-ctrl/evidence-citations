"""Closed EN/TR/FR grammar. Only complete, explicitly bound claims can pass."""
from dataclasses import replace
import re
import unicodedata

from ._money import MONEY_PATTERN, parse_money_amount
from ._linguistics import sentence_boundaries
from .models import Segment

POLICY = 'multilingual-typed-1'


def _fold(text):
    text = text.casefold().replace('ı', 'i').replace('’', "'")
    return ''.join(c for c in unicodedata.normalize('NFD', text)
                   if not unicodedata.combining(c))


def _normalize(text):
    return ' '.join(_fold(text).split()).removesuffix('.')


_AMOUNT = r'(?P<amount>' + MONEY_PATTERN + r')'
_ADMIN = r'(?P<admin>' + MONEY_PATTERN + r')'
_MONTH = r'(?P<months>[1-9][0-9]?|one|two|three|four|five|six|bir|iki|uc|dort|bes|alti|un|deux|trois|quatre|cinq)'
_MONTH_COUNTS = {word: i for i, words in enumerate(
    ('one bir un', 'two iki deux', 'three uc trois', 'four dort quatre',
     'five bes cinq', 'six alti six'), 1) for word in words.split()}

_PAYMENT = (
    r'all incoming students must pay (?:an? )?' + _ADMIN + r' administrative fee and (?:a )?' +
    _AMOUNT + r' (?:security )?deposit along with the first month\'s rent',
    r'konaklama baslangicinda (?:' + _ADMIN + r' )?idari ucret, ' + _AMOUNT +
    r' depozito ve ilk ayin kirasi odenmelidir',
    r"(?:tous les nouveaux etudiants doivent payer|a l'arrivee, il faut payer) des frais (?:de dossier|administratifs)" +
    r'(?: de ' + _ADMIN + r')?, un depot de garantie de ' + _AMOUNT + r' et le premier mois de loyer',
)
_REFUND = (
    r'(?:the (?:security )?deposit of ' + _AMOUNT + r'|this deposit) is refunded after departure \(within ' + _MONTH + r' months?\)',
    r'the (?:security )?deposit of ' + _AMOUNT + r' is refunded within ' + _MONTH + r' months? (?:after|of) (?:the student\'s )?departure',
    _AMOUNT + r" depozito,? ogrencinin ayrilmasindan sonra " + _MONTH + r' ay icinde iade edilir',
    r'le depot de garantie de ' + _AMOUNT + r' est rembourse dans les ' + _MONTH + r' mois suivant le depart',
)
_BANK = (
    r'please keep your french bank account open for ' + _MONTH +
    r' months? following your departure or give your home country bank account details to the accounting department',
    r'depozitonun iadesi icin fransiz banka hesabinin ayrilistan sonra ' + _MONTH +
    r' ay acik tutulmasi veya kendi ulkenizdeki banka hesabi bilgilerinin muhasebe birimine verilmesi gerekir',
    r'pour le remboursement du depot de garantie, conservez votre compte bancaire francais ouvert pendant ' + _MONTH +
    r' mois apres votre depart ou communiquez les coordonnees de votre compte bancaire dans votre pays au service comptable',
)
_RENT = (
    r'(?:the )?monthly rent (?:is|equals) ' + _AMOUNT,
    r'(?:the )?annual rent (?:is|equals) ' + _AMOUNT,
    r'aylik kira ' + _AMOUNT + r'(?: tutarindadir)?',
    r'yillik kira ' + _AMOUNT + r'(?: tutarindadir)?',
    r'le loyer mensuel (?:est de|s\'eleve a) ' + _AMOUNT,
    r'le loyer annuel (?:est de|s\'eleve a) ' + _AMOUNT,
)
_REGISTRATION = (
    r'(?:the )?registration fee (?:is|equals) ' + _AMOUNT,
    r'kayit ucreti ' + _AMOUNT + r'(?: tutarindadir)?',
    r"les frais d'inscription (?:sont de|s'elevent a) " + _AMOUNT,
)
_DATE_VALUE = r'(?P<day>[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}(?:er|st|nd|rd|th)? [a-z]+ [0-9]{4}|[a-z]+ [0-9]{1,2}(?:st|nd|rd|th)?,? [0-9]{4})'
_DATE = (
    r'(?:the )?(?P<event>summer school|winter holidays|second semester) (?P<slot>starts|ends) on ' + _DATE_VALUE,
    r'(?P<event>yaz okulu|kis tatili|ikinci donem) ' + _DATE_VALUE + r' tarihinde (?P<slot>baslar|biter)',
    r"(?P<event>l'ecole d'ete|les vacances d'hiver|le deuxieme semestre) (?P<slot>commence(?:nt)?|se termine(?:nt)?) le " + _DATE_VALUE,
)
_EVENT = {
    'summer school':'summer-school', 'yaz okulu':'summer-school', "l'ecole d'ete":'summer-school',
    'winter holidays':'winter-holidays', 'kis tatili':'winter-holidays', "les vacances d'hiver":'winter-holidays',
    'second semester':'second-semester', 'ikinci donem':'second-semester', 'le deuxieme semestre':'second-semester',
}
_POLICY = {
    'insurance-required': (
        r'(?:civil liability housing insurance|housing civil liability insurance) is mandatory',
        r'konut medeni sorumluluk sigortasi zorunludur',
        r"l'assurance responsabilite civile habitation est obligatoire",
    ),
    'insurance-vendors': (
        r'civil liability housing insurance is mandatory and can be purchased from (?:either )?insurance companies or banks',
        r'konut medeni sorumluluk sigortasi zorunludur; bu sigorta sigorta sirketlerinden veya bankalardan alinabilir',
        r"l'assurance responsabilite civile habitation est obligatoire et peut etre souscrite aupres d'une compagnie d'assurance ou d'une banque",
    ),
    'shared-damage': (
        r'any damage in communal areas will be charged to the person responsible',
        r'ortak alanlarda meydana gelen hasarlar,? sorumlu kisiye yansitilir',
        r'les dommages dans les parties communes sont factures a la personne responsable',
    ),
    'tenant-chores': (
        r'the tenant is expected to carry out household chores',
        r"(?:kiracinin|ogrencinin) ev islerini yerine getirmesi beklenir",
        r'le locataire est cense effectuer les taches menageres',
    ),
    'foreign-bank-fees': (
        r'(?:note that )?bank fees will be taken from your deposit if it is refunded to your home country bank account',
        r'les frais bancaires seront deduits de votre depot si celui-ci est rembourse sur votre compte bancaire dans votre pays',
    ),
    'possible-foreign-bank-fees': (
        r'bank fees may be deducted from your deposit if it is refunded to your home country bank account',
        r'depozito kendi ulkenizdeki banka hesabina gonderilirse olusabilecek banka masraflari depozitodan kesilebilir',
        r'les frais bancaires peuvent etre deduits de votre depot si celui-ci est rembourse sur votre compte bancaire dans votre pays',
    ),
}

_UTILITY_WORDS = {
    'heating': ('heating','isinma','chauffage'), 'electricity': ('electricity','elektrik','electricite'),
    'water': ('water','su','eau'), 'furniture': ('furniture','mobilya','mobilier'),
    'taxes': ('taxes','vergiler','taxes'), 'waste': ('rubbish removal','cop toplama','collecte des dechets'),
    'communal-areas': ('use of communal areas','ortak alanlarin kullanimi','utilisation des parties communes'),
    'delivery': ('the delivery service','teslimat hizmeti','service de livraison'),
}
_UTILITY_ALIASES = {term:key for key, aliases in _UTILITY_WORDS.items() for term in aliases}
_UTILITIES = (
    r'accommodation charges (?:also )?include (?P<items>.+)',
    r'konaklama ucretlerine (?P<items>.+) dahildir',
    r"les frais d'hebergement comprennent (?P<items>.+)",
)


def _money(value):
    amount = parse_money_amount(value)
    return (amount.value, amount.currency) if amount else None


def _months(value):
    return int(value) if value.isascii() and value.isdecimal() else _MONTH_COUNTS[value]


def _parse(text, *, inherited=None):
    for pattern in _PAYMENT:
        if match := re.fullmatch(pattern, text):
            deposit = _money(match['amount'])
            admin = _money(match['admin']) if match['admin'] else None
            if deposit and (admin or not match['admin']):
                return {'entry-fee': admin, 'entry-deposit': deposit, 'entry-rent': 'first-month'}
    for pattern in _REFUND:
        if match := re.fullmatch(pattern, text):
            amount = _money(match['amount']) if match['amount'] else inherited
            if amount:
                return {'deposit-refund': (amount, 'after-departure', 'within', _months(match['months']))}
    for pattern in _BANK:
        if match := re.fullmatch(pattern, text):
            return {'deposit-bank-options': (_months(match['months']), 'after-departure')}
    for i, pattern in enumerate(_RENT):
        if match := re.fullmatch(pattern, text):
            if amount := _money(match['amount']):
                return {'rent': (amount, ('monthly','annual')[i % 2])}
    for pattern in _REGISTRATION:
        if match := re.fullmatch(pattern, text):
            if amount := _money(match['amount']):
                return {'registration-fee': amount}
    for pattern in _DATE:
        if match := re.fullmatch(pattern, text):
            from ._legacy import citation_date_values
            dates = citation_date_values(match['day'])
            if len(dates) != 1 or dates[0]['raw'] != match['day']:
                return None
            slot = 'start' if match['slot'] in ('starts','baslar','commence','commencent') else 'end'
            return {'calendar': (_EVENT[match['event']], slot, dates[0]['value'])}
    for key, patterns in _POLICY.items():
        if any(re.fullmatch(pattern, text) for pattern in patterns):
            implied = {'insurance-vendors':'insurance-required',
                       'foreign-bank-fees':'possible-foreign-bank-fees'}.get(key)
            return {key:True, implied:True} if implied else {key:True}
    for pattern in _UTILITIES:
        if match := re.fullmatch(pattern, text):
            items = re.split(r',? (?:and|ve|et) |, ', match['items'])
            if all(item in _UTILITY_ALIASES for item in items):
                return {'utilities': frozenset(_UTILITY_ALIASES[item] for item in items)}
    return None


def _statement(text):
    if len(text) > 1000:
        return None
    pieces = re.split(r'\.\s+|;\s+(?=(?:ogrencinin|kiracinin) ev islerini)', _normalize(text))
    facts = {}
    previous = {}
    for piece in pieces:
        parsed = _parse(piece, inherited=previous.get('entry-deposit'))
        if parsed is None or facts.keys() & parsed.keys():
            return None
        facts.update(parsed)
        previous = parsed
    return facts


def _proof(left, quote):
    right = _statement(quote)
    if not right:
        return None
    for key, value in left.items():
        if key not in right:
            return None
        if key == 'entry-fee' and value is None:
            continue  # Payment is stated, but the claim leaves its amount unspecified.
        if key == 'utilities':
            if not value <= right[key]:
                return None
        elif value != right[key]:
            return None
    return {'policy': POLICY, 'rules': sorted(left), 'coverage': 'complete-typed-claim'}


def multilingual_evidence(claim, quote):
    """Match typed facts; never use a model's translation as authority."""
    left = _statement(claim)
    return _proof(left, quote) if left else None


def complete_quote(core, record, source):
    """Complete a unique quote using its sentence and one immediate antecedent."""
    left = _statement(core['citation_gorunur_metin'](record.supports or record.answer))
    if not left or _proof(left, record.quote) or record.table_row or (
            record.context is not None and record.context != record.quote):
        return record
    matches = []
    for segment in source.segments:
        if (record.page is not None and record.page != segment.page) or len(segment.text) > 12000:
            continue
        surface, positions = core['citation_surface_index'](segment.text)
        for start, end in core['citation_surface_occurrences'](surface, record.quote):
            matches.append((segment, positions[start], positions[end-1]+1))
            if len(matches) > 1:
                return record
    if len(matches) != 1:
        return record
    segment, start, end = matches[0]
    text = segment.text
    boundaries = list(sentence_boundaries(text))
    sentence_starts = [0, *(b.end() for b in boundaries if b.end() <= start)]
    sentence_end = next((b.start()+1 for b in boundaries if b.start()+1 >= end), len(text))
    for left_edge in reversed(sentence_starts[-2:]):
        prefix = text[left_edge:start]
        # A physical list marker may introduce a paragraph after a page heading.
        markers = list(re.finditer(r'(?:^|\n)\s*[>•\x07]+\s*[\x07 ]*', prefix))
        if markers:
            left_edge += markers[-1].end()
        quote = text[left_edge:sentence_end].strip()
        if len(quote) <= len(record.quote)+350 and _proof(left, quote):
            return replace(record, quote=quote, context=quote, page=segment.page)
    return record


def page_boundary_quote(core, record, source, read_page):
    """Recover one exact, overlapping quote on an already authorized page."""
    left = _statement(core['citation_gorunur_metin'](record.supports or record.answer))
    if not left or record.table_row or source.tables or source.facts or (
            record.context is not None and record.context != record.quote):
        return None
    if len(source.segments)>3 or (_proof(left, record.quote) and
            core['citation_literal_span'](source.passage, record.quote) is not None):
        return None
    matches = []
    for segment in source.segments:
        page = segment.page
        if page is None or (record.page is not None and record.page != page):
            continue
        authorized = core['citation_surface_index'](segment.text)[0]
        if not 48 <= len(authorized) <= 12000:
            continue
        raw = read_page(source.document_id,page)
        if not raw or len(raw)>12000:
            continue
        surface, positions = core['citation_surface_index'](raw)
        start = surface.find(authorized)  # An old parent may begin midword.
        if start < 0 or surface.find(authorized, start+1) >= 0:
            continue
        candidate = record
        locations = core['citation_surface_occurrences'](surface,record.quote)
        if len(locations)==1:
            left_edge,right_edge = locations[0]
        elif not locations:
            # The LLM may also have copied the cut word. Only allow exact
            # characters at the authorized boundary, with no fuzzy matching.
            fragment = core['citation_surface_index'](record.quote)[0]
            edge = surface.find(fragment)
            if edge<0 or surface.find(fragment,edge+1)>=0:
                continue
            left_edge,right_edge = edge,edge+len(fragment)
            if left_edge==start:
                while left_edge and surface[left_edge-1].isalnum():
                    left_edge -= 1
            if right_edge==start+len(authorized):
                while right_edge<len(surface) and surface[right_edge].isalnum():
                    right_edge += 1
            if (left_edge,right_edge)==(edge,edge+len(fragment)):
                continue
            candidate = replace(record,quote=raw[positions[left_edge]:positions[right_edge-1]+1],
                                context=None)
        else:
            continue
        overlap = min(start+len(authorized),right_edge)-max(start,left_edge)
        if overlap<32 or right_edge-left_edge-overlap>24:
            continue
        full = replace(source,passage=raw,segments=(Segment(text=raw,page=page),))
        proposed = complete_quote(core,candidate,full)
        if not _proof(left,proposed.quote):
            continue
        proof = replace(full,passage=proposed.quote,segments=(Segment(text=proposed.quote,page=page),))
        matches.append((replace(proposed,page=page),proof))
    return matches[0] if len(matches)==1 else None
