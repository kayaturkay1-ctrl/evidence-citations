"""Bounded exact money parsing shared by controlled and legacy checks.

No FX, float, ambient Decimal context or guessed locale. One separator with
three trailing digits is ambiguous; repeated valid thousands groups are not.
"""
from dataclasses import dataclass
import re

_CURRENCIES = {'€':'EUR','eur':'EUR','euro':'EUR','euros':'EUR',
    '$':'USD','usd':'USD','dollar':'USD','dollars':'USD','dolar':'USD',
    '£':'GBP','gbp':'GBP','pound':'unspecified-pound','pounds':'unspecified-pound',
    'cad':'CAD','canadian dollar':'CAD','canadian dollars':'CAD',
    'aud':'AUD','australian dollar':'AUD','australian dollars':'AUD',
    '₺':'TRY','try':'TRY','tl':'TRY','turkish lira':'TRY','livres turques':'TRY','turk lirasi':'TRY'}
_SPACE = r'[ \u00a0\u202f]'
_CUR = r'(?:canadian dollars?|australian dollars?|turkish lira|livres turques|turk lirasi|euros?|dollars?|pounds?|dolar|eur|usd|gbp|cad|aud|try|tl|[€$£₺])'
_NUMBER = r'(?:\d{1,3}(?:[ \u00a0\u202f]\d{3}){1,7}(?:[.,]\d{1,2})?|\d{1,24}(?:[.,]\d{1,24}){0,8})'
_SCALE = r'(?:(?: thousand| million| billion)|(?: ?m))?'
MONEY_PATTERN = r'(?:'+_CUR+_SPACE+r'*'+_NUMBER+_SCALE+r'|'+_NUMBER+_SCALE+_SPACE+r'+'+_CUR+r')'
_FULL = re.compile(r'(?:(?P<prefix>'+_CUR+r')'+_SPACE+r'*)?(?P<number>'+_NUMBER+r')(?P<scale>'+_SCALE+r')'+_SPACE+r'*(?P<suffix>'+_CUR+r')?',re.I)
_SCAN = re.compile(r'(?<![\w.,+−-])'+MONEY_PATTERN+r'(?![\w.,])',re.I)

@dataclass(frozen=True)
class MoneyAmount:
    value: str
    currency: str
    number_start: int
    number_end: int
    scale: str


def _number_parts(raw):
    raw = re.sub(r'[\u00a0\u202f]', ' ', raw)
    if ' ' in raw:
        if not re.fullmatch(r'\d{1,3}(?: \d{3})+(?:[.,]\d{1,2})?',raw):return None
        raw=raw.replace(' ','').replace(',','.')
    elif ',' in raw and '.' in raw:
        decimal=',' if raw.rfind(',')>raw.rfind('.') else '.'
        group='.' if decimal==',' else ','
        whole,fraction=raw.rsplit(decimal,1)
        if not re.fullmatch(r'\d{1,3}(?:'+re.escape(group)+r'\d{3})+',whole) or not re.fullmatch(r'\d{1,2}',fraction):return None
        raw=whole.replace(group,'')+'.'+fraction
    elif ',' in raw or '.' in raw:
        separator=',' if ',' in raw else '.'
        if raw.count(separator)>1:
            if not re.fullmatch(r'\d{1,3}(?:'+re.escape(separator)+r'\d{3}){2,7}',raw):return None
            raw=raw.replace(separator,'')
        else:
            whole,fraction=raw.split(separator)
            if len(fraction) not in (1,2):return None
            raw=whole+'.'+fraction
    whole,_,fraction=raw.partition('.')
    if len(whole+fraction)>24:return None
    return whole,fraction


def parse_money_amount(text):
    if not isinstance(text,str) or len(text)>120:return None
    match=_FULL.fullmatch(text)
    if match is None:return None
    prefix,suffix=match['prefix'],match['suffix']
    if bool(prefix)==bool(suffix):return None
    parts=_number_parts(match['number'])
    if parts is None:return None
    whole,fraction=parts
    scale=match['scale'].strip().casefold()
    exponent={'':0,'thousand':3,'million':6,'m':6,'billion':9}[scale]
    digits=whole+fraction;point=len(whole)+exponent
    digits=digits.ljust(point,'0')
    integer=digits[:point].lstrip('0') or '0';tail=digits[point:].rstrip('0')
    value=integer+('.'+tail if tail else '')
    return MoneyAmount(value,_CURRENCIES[(prefix or suffix).casefold()],
                       match.start('number'),match.end('number'),scale)


def money_spans(text):
    """Complete unambiguous money tokens, with numeric offsets in input text."""
    if not any(c.isdigit() for c in text):return []
    result=[]
    for match in _SCAN.finditer(text):
        amount=parse_money_amount(match.group())
        if amount is not None:
            result.append((match.start()+amount.number_start,match.start()+amount.number_end,amount))
    return result
