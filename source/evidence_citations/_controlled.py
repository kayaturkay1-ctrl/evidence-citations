"""Closed grammar with complete typed bindings; not unrestricted NLI.

Unknown qualifiers, clauses, references and syntax abstain. Every supported
statement is consumed in full. Original evidence text is never rewritten.
"""
import re
import unicodedata
from ._money import MONEY_PATTERN, parse_money_amount

POLICY='controlled-statements-2'
RULES={'finance':'finance-bound-values-1','headquarters':'headquarters-present-1',
    'employees':'employee-count-past-1','employees-present':'employee-count-present-1',
    'hq+employees':'headquarters-present-employees-past-1',
    'hq+employees-present':'headquarters-present-employees-present-1'}
_CUE=re.compile(r'\b(?:revenue|profit|headquarters|headquartered|employed|employs|employees?|headcount)\b',re.I)
# No wildcard name capture: preserve real punctuation, require letter-bearing
# words, and forbid scope/predicate operators being absorbed as entity names.
_WORD=r'[^\W_](?:[^\W_]|[.\x27’&-]){0,39}'
_NAME=_WORD+r'(?: (?:&|'+_WORD+r')){0,7}'
_BLOCKED=frozenset(('if when unless not never no without formerly former future '
    'forecast projected estimated hypothetical alleged allegedly approximately '
    'only at least most before after during reported reporting generated '
    'earned revenue profit headquartered headquarters employed employees '
    'employs had has was were is are will would could should may might '
    'denied denies says said according and or but division subsidiary branch').split())
_ENTITY=r'(?P<entity>'+_NAME+')'
_PLACE=r'(?P<place>'+_NAME+r'(?:, [a-z]\.[a-z]\.)?)'
_AMOUNT=r'(?P<amount>'+MONEY_PATTERN+')'
_WHEN=r'(?P<when>(?:(?:fiscal year|calendar year|year) )?(?:19|20|21)\d{2}|fy ?(?:19|20|21)\d{2})'
_PERIOD=r'(?:in|during|for) '+_WHEN
_ATTR=r'(?P<attribute>profit|revenue)'
_CORES=[
    (_ENTITY+r' reported '+_ATTR+r' of '+_AMOUNT,'reported'),
    (_ENTITY+r' (?:recorded|posted) '+_ATTR+r' of '+_AMOUNT,'reported'),
    (_ENTITY+r"['’]s "+_ATTR+r' (?:was|totaled|totalled) '+_AMOUNT,'asserted'),
    (_ENTITY+r' '+_ATTR+r' was '+_AMOUNT,'asserted'),
    (_ENTITY+r' (?:earned|generated) '+_AMOUNT+r' in '+_ATTR,'asserted'),
    (_ENTITY+r' generated (?:a )?(?P<attribute>profit) of '+_AMOUNT,'asserted'),
    (r'(?:the )?'+_ATTR+r' of '+_ENTITY+r' (?:was|totaled|totalled) '+_AMOUNT,'asserted'),
    (_ATTR+r' for '+_ENTITY+r' was '+_AMOUNT,'asserted'),
    (r'(?:the )?'+_ATTR+r' of '+_ENTITY+r' was reported at '+_AMOUNT,'reported'),
]
_FINANCE=[(re.compile(p),status) for core,status in _CORES
          for p in (core+r',? '+_PERIOD,_PERIOD+r', '+core)]
_FINANCE += [(re.compile(p),status) for p,status in (
    (_ENTITY+r"['’]s "+_WHEN+' '+_ATTR+r' was '+_AMOUNT,'asserted'),
    (_ENTITY+r"['’]s "+_ATTR+r' \('+_WHEN+r'\) was '+_AMOUNT,'asserted'),
    (_ENTITY+r"['’]s "+_ATTR+r', '+_PERIOD+r', was '+_AMOUNT,'asserted'),
    (_ENTITY+r' reported '+_WHEN+' '+_ATTR+r' of '+_AMOUNT,'reported'),
)]
_HQ=[re.compile(p) for p in (
    _ENTITY+r' is headquartered in '+_PLACE,
    _ENTITY+r' has its headquarters in '+_PLACE,
    r'in '+_PLACE+r', '+_ENTITY+r' has its headquarters',
    _ENTITY+r"['’]s headquarters are (?:located )?in "+_PLACE,
    r'the headquarters of '+_ENTITY+r' are (?:located )?in '+_PLACE,
    _PLACE+r' is the location of '+_ENTITY+r"['’]s headquarters")]
_COUNT=r'(?P<count>\d{1,9})'
_EMPLOYEES=[(re.compile(p),tense) for p,tense in (
    (_ENTITY+r' employed '+_COUNT+r' people','past'),
    (_ENTITY+r' had (?:a total of )?'+_COUNT+r' employees','past'),
    (_ENTITY+r"['’]s employee headcount was "+_COUNT,'past'),
    (r'the employee count at '+_ENTITY+r' was '+_COUNT,'past'),
    (_ENTITY+r' employs '+_COUNT+r' people','present'),
    (_ENTITY+r' has (?:a total of )?'+_COUNT+r' employees','present'),
)]


def _valid_name(value):
    if not value or len(value)>100:return False
    words=value.replace('’',"'").split()
    return not any(word.strip(".'-") in _BLOCKED or
        (word!='&' and not any(c.isalpha() for c in word)) for word in words)


def _normalize(text):
    value=' '.join(unicodedata.normalize('NFC',text).casefold().split())
    return value[:-1] if value.endswith('.') else value


_STREAK = (r"(?P<ordinal>[1-9]\d{0,3}(?:st|nd|rd|th)) consecutive year of "
           r"(?P<event>dividend (?:increases|payments)|revenue growth|profit growth)")
_STREAK_FORMS = (
    re.compile(_ENTITY + r" marked its " + _STREAK),
    re.compile(r"this marked the " + _STREAK + r" for " + _ENTITY),
)


def annual_streak_evidence(claim, quote):
    """Require the entire assertion and all three bindings on both sides."""
    def bindings(text):
        if len(text) > 400 or "consecutive year of" not in text.lower():
            return None
        for pattern in _STREAK_FORMS:
            match = pattern.fullmatch(_normalize(text))
            if match and _valid_name(match["entity"]):
                return match.groupdict()
        return None

    left = bindings(claim)
    if left and left == bindings(quote):
        return {"policy": "annual-streak-1", **left}
    return None


def _period(value):
    if value.startswith('fy'):return value[2:].strip(),'fiscal year'
    return value[-4:],value[:-4].strip() or 'unqualified-year'


def _atomic(value):
    if 'revenue' in value or 'profit' in value:
        for pattern,status in _FINANCE:
            match=pattern.fullmatch(value)
            if match and _valid_name(match['entity']):
                amount=parse_money_amount(match['amount'])
                if amount is None:continue
                year,period=_period(match['when'])
                return ('finance',match['entity'],match['attribute'],amount.value,
                        '',amount.currency,year,period,status,'past')
    if 'headquarter' in value:
        for pattern in _HQ:
            match=pattern.fullmatch(value)
            if match and _valid_name(match['entity']) and _valid_name(match['place']):
                return ('headquarters',(('headquarters',match['entity'],match['place'],'present'),))
    if any(word in value for word in ('employ','headcount')):
        for pattern,tense in _EMPLOYEES:
            match=pattern.fullmatch(value)
            if match and _valid_name(match['entity']):
                kind='employees' if tense=='past' else 'employees-present'
                return (kind,(('employees',match['entity'],str(int(match['count'])),tense),))
    return None


def parse_statement(text):
    if not isinstance(text,str) or len(text)>1200 or not _CUE.search(text):return None
    value=_normalize(text)
    result=_atomic(value)
    if result is not None:return result
    # Exactly two complete relations and one shared, explicit subject. No
    # arbitrary atomization, OR, pronoun inference or partial-claim approval.
    parts=re.split(r',? and ',value)
    if len(parts)!=2:return None
    left=_atomic(parts[0])
    if left is None or left[0]=='finance':return None
    entity=left[1][0][1]
    right=_atomic(parts[1])
    if right is None and re.match(r'(?:is headquartered|has its headquarters|employed|had|has|employs) ',parts[1]):
        right=_atomic(entity+' '+parts[1])
    if right is None or right[0]=='finance' or right[1][0][1]!=entity:return None
    facts=left[1]+right[1]
    if {f[0] for f in facts}!={'headquarters','employees'}:return None
    facts=tuple(sorted(facts,key=lambda f:f[0]!='headquarters'))
    kind='hq+employees' if facts[1][3]=='past' else 'hq+employees-present'
    return kind,facts


def support_details(statement):
    kind=statement[0]
    if kind=='finance':
        fields=('entity','attribute','value','scale','currency','year','period','reporting_status','tense')
        facts=[dict(zip(fields,statement[1:]))]
    else:
        facts=[dict(entity=entity,attribute=attribute,value=value,tense=tense)
               for attribute,entity,value,tense in statement[1]]
    details={'policy':POLICY,'rule_id':RULES[kind],'facts':facts,'coverage':'complete-statements'}
    if kind=='finance':
        details['amount_representation']='exact-currency-major-units'
        if statement[5]=='USD':details['currency_convention']='unqualified-dollar-is-USD'
    return details


def controlled_evidence(answer,text,prepared=None):
    from ._legacy import citation_cached
    left=citation_cached(prepared,('controlled-statement',answer),lambda:parse_statement(answer))
    if left is None:return None
    right=citation_cached(prepared,('controlled-statement',text),lambda:parse_statement(text))
    if left!=right:return None
    # Coverage is the entire original statement on both sides. Names cannot
    # absorb free numeric/qualifier tokens; all quantities belong to typed
    # amount, period or count slots. Unparsed/partial statements never qualify.
    return {'quote':text,'method':POLICY,'matched_statement':left,
            'quantity_coverage':{'answer':(0,len(answer)),'quote':(0,len(text))},
            'support_details':support_details(left)}
