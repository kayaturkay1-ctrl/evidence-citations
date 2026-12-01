"""Conservative field clauses in prose; this is not a translation/NLI model.

Only explicit labels and complete typed values are parsed. A leading entity or
other clause remains outside the supported span; qualifiers are never discarded.
"""
import re
from ._negation import has_negation
from ._field_labels import PROSE_LABELS as _LABELS, SCOPED_FIELDS, labels_match
_CANONICAL = dict(birth_date='Doğum tarihi',birth_place='Doğum yeri',start_date='Eğitim başlangıcı',
                 duration='Değişim süresi',student_id='Öğrenci numarası',email='E-posta',
                 program='Kayıtlı bölüm',status='Kayıt statüsü')
_ENDING = re.compile(r'\s+(?:olarak\s+(?:belirtilmi[şs]tir|g[oö]r[uü]nmektedir|kay[iı]tl[iı]d[iı]r|kaydedilmi[şs]tir)|[şs]eklindedir)\s*$',re.I)
_BLOCKED = r'\b(?:not|never|no|without|sans|pas|değil(?:dir)?|degil(?:dir)?|yok(?:tur)?|olmaz|olabilir|olmal[iı]|önce|once|sonra|before|after|avant|apres|eğer|eger|sadece|yaln[iı]zca|varsay[iı]m|yaklaş[iı]k|yaklas[iı]k|approximately|about|at least|at most)\b'
_DURATION = re.compile(r'(?:\d+\s+(?:ay|gün|gun|yıl|yil|months?|days?|years?|mois|jours?|ans?))(?:\s+\d+\s+(?:ay|gün|gun|yıl|yil|months?|days?|years?|mois|jours?|ans?))*',re.I)


def field_claim(text, *, allow_prefix=False):
    from . import _legacy as c
    text=c.citation_gorunur_metin(text).strip()
    if ':' in text or '?' in text or len(text)>1200:return None
    normalized,positions=c.citation_text_index(text)
    matches=[]
    for kind,pattern in _LABELS.items():
        for match in re.finditer(r'\b(?:'+pattern+r')\b',normalized):
            matches.append((kind,positions[match.start()],positions[match.end()-1]+1))
    if len(matches)!=1:return None
    kind,start,label_end=matches[0]
    if start and not allow_prefix:return None
    # 'No' is a field abbreviation; preserve negative words outside the label.
    if has_negation(text[:start]+' '+text[label_end:],_BLOCKED) and kind not in ('student_id','email'):return None
    if has_negation(text[:start],_BLOCKED):return None
    value=text[label_end:].strip().rstrip('.,;!').strip()
    value=_ENDING.sub('',value).strip()
    if len(value)>=2 and (value[0],value[-1]) in [('“','”'),('"','"'),("'","'"),('‘','’')]:value=value[1:-1]
    if not value or len(value)>300:return None
    if kind in ('birth_date','start_date'):
        dates=c.citation_date_values(value)
        if len(dates)!=1 or value.strip()!=dates[0]['raw']:return None
    elif kind=='duration':
        if _DURATION.fullmatch(value) is None:return None
    elif kind=='student_id':
        if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{1,39}',value) is None or not re.search(r'\d',value):return None
    elif kind=='email':
        if re.fullmatch(r'[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>.]+',value) is None:return None
    elif kind=='birth_place':
        if not value or len(value)>80 or re.search(r'[\d:;!?]',value):return None
    return dict(kind=kind,value=value,span=text[start:],start=start,canonical=_CANONICAL[kind]+': '+value)


def prose_evidence(answer,text):
    from . import _legacy as c
    claim=field_claim(answer)
    if claim is None:return None
    proof=c.citation_field_evidence(claim['canonical'],text)
    if proof:return dict(proof,method='field-prose-'+claim['kind'])
    found=[]
    for row in c.citation_field_rows(text):
        if claim['kind'] not in row['fields']:continue
        if claim['kind'] in SCOPED_FIELDS and not labels_match(
                claim['kind'], claim['canonical'].split(':', 1)[0], row['label'], c.citation_normalize):
            continue
        raw=row['value'].strip().rstrip('.!?')
        if has_negation(raw,_BLOCKED):continue
        if claim['kind']=='duration' and _DURATION.fullmatch(raw):
            key=lambda value:sorted(c.citation_quantity_identity(f) for f in c.citation_quantity_facts(value))
            if key(raw)==key(claim['value']):found.append(dict(quote=raw,context=row['text'],method='field-prose-duration'))
        elif claim['kind']=='birth_place' and row['fields']=={'birth_date','birth_place'}:
            dates=c.citation_date_values(raw)
            if len(dates)!=1 or raw[:dates[0]['start']].strip():continue
            tail=raw[dates[0]['end']:]
            if not tail.startswith(','):continue
            place=tail[1:].strip()
            if c.citation_surface_index(place)[0]==c.citation_surface_index(claim['value'])[0]:
                found.append(dict(quote=place,context=row['text'],method='field-prose-birth-place'))
    return found[0] if len(found)==1 else None


def field_scope_issue(answer, text):
    """Explicitly different field labels cannot become model-aligned support."""
    from . import _legacy as c
    answer = c.citation_gorunur_metin(answer)
    claim = field_claim(answer, allow_prefix=True)
    label = claim['canonical'].split(':', 1)[0] if claim else answer.split(':', 1)[0] if ':' in answer else ''
    kinds = c.citation_fields(label) & SCOPED_FIELDS
    if not kinds:
        return None
    rows = c.citation_field_rows(text)
    for kind in kinds:
        related = [row for row in rows if kind in row['fields']]
        if related and not any(labels_match(kind, label, row['label'], c.citation_normalize) for row in related):
            return 'field_scope_mismatch'
    return None


def scoped_contexts(core, record, source):
    """Propose an explicit institution heading plus its field, not entailment.

    Never infer an institution from an email domain. A personal/contact block
    may precede its academic heading only when an explicit identity row binds
    the adjacent sections. Unknown headings, prose and page boundaries stop it.
    """
    answer = core['citation_gorunur_metin'](record.answer).strip()
    claim = field_claim(answer, allow_prefix=True)
    if not claim or not claim['start'] or record.context or record.table_row:
        return []
    prefix = answer[:claim['start']].strip()
    match = re.fullmatch(r"(.+?)(?:['’](?:da|de|ta|te)ki|\s+i[çc]in\s+kullan[iı]lan)", prefix, re.I)
    if not match or has_negation(prefix, _BLOCKED):
        return []
    entity = core['citation_fold'](match[1])
    if len(entity) > 100 or not 1 <= len(entity.split()) <= 8:
        return []
    def label(line):
        return re.sub(r'^[^\w]+', '', core['citation_fold'](line)).strip().strip(' #*_')
    def institution(line):
        found = re.fullmatch(r'(?:akademik bilgiler|ogrenci bilgileri|egitim bilgileri|'
                             r'academic information|student information|contact details)\s*\(([^()]+)\)', label(line))
        return found[1].strip() if found else None
    def fields(lines):
        rows = [line for line in lines if line.strip()]
        return bool(rows) and all(':' in line and core['citation_field_rows'](line) for line in rows)
    windows = []
    segments = [(s.page, s.text) for s in source.segments] if source.segments else [(None, source.passage)]
    for page, raw in segments:
        if record.page is not None and record.page != page:
            continue
        lines = raw.splitlines(keepends=True)
        for i, line in enumerate(lines):
            if core['citation_literal_span'](line, record.quote) is None or not prose_evidence(claim['span'], line):
                continue
            left, right = i, i + 1
            # Only contiguous label/value rows inherit a preceding named heading.
            while left > 0 and i-left < 10 and fields([lines[left-1]]):
                left -= 1
            if left > 0 and institution(lines[left-1]) == entity:
                left -= 1
            elif (claim['kind'] == 'email' and right < len(lines)
                  and institution(lines[right]) == entity and left > 0
                  and label(lines[left-1]) in {'kisisel ve iletisim bilgileri', 'personal and contact information'}
                  and any(re.match(r'(?:isim\s*/\s*soyisim|adi? soyadi?|name)\s*:', label(row)) for row in lines[left:i])
                  and all(re.match(r'(?:isim\s*/\s*soyisim|adi? soyadi?|name|dogum tarihi(?: ve yeri)?|'
                                   r'date of birth|ogrenci e-posta adresi|student e-mail address)\s*:', label(row))
                          for row in lines[left:right])):
                left -= 1
                right += 1
            else:
                continue
            context = ''.join(lines[left:right]).strip()
            if len(context) > 1200:
                continue
            # A competing value for the same field is not a disambiguation hint.
            if any(claim['kind'] in core['citation_fields'](row.split(':', 1)[0])
                   and not prose_evidence(claim['span'], row) for row in lines[left:right] if ':' in row):
                continue
            windows.append((page, context))
            if len(windows) > 1:
                return []
    return windows
