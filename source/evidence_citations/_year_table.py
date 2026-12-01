"""Check annual financial statement cells against the registered PDF."""
import re
import unicodedata
from decimal import Decimal, localcontext


def fold(text):
    text = text.lower().replace("ı", "i").replace("’", "'")
    return " ".join("".join(c for c in unicodedata.normalize("NFKD", text)
                            if not unicodedata.combining(c)).split())


SCALES = {"thousand": 1000, "bin": 1000, "million": 10**6, "milyon": 10**6,
          "billion": 10**9, "milyar": 10**9}
ROW_NAMES = {"toplam satis maliyeti": "total cost of revenue", "satis maliyeti": "total cost of revenue",
             "toplam donen varliklari": "total current assets", "toplam donen varliklar": "total current assets",
             "toplam kisa vadeli yukumlulukleri": "total current liabilities",
             "faaliyetlerden saglanan net nakit": "net cash provided by operating activities",
             "odenen temettu": "dividends paid"}
ENTITY = r"(?P<entity>[\w&.,' -]{1,80}?)"
METRIC = r"(?P<metric>[\w ,&'/-]{2,100}?)"
YEAR = r"(?P<year>(?:19|20)\d\d)"
EN_NUMBER = r"(?P<num>-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
TR_NUMBER = r"(?P<num>-?(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?)"
EN_AMOUNT = EN_NUMBER + r" (?P<scale>million|billion|thousand) (?P<currency>dollars|euros|pounds)"
SYMBOL_AMOUNT = r"(?P<currency>[$€£])\s*" + EN_NUMBER + r" (?P<scale>million|billion|thousand)"
TR_AMOUNT = TR_NUMBER + r" (?P<scale>bin|milyon|milyar) (?P<currency>dolar|avro|euro|sterlin)"
FORMS = [
    (ENTITY + r"'s " + METRIC + r" (?P<time>in|at the end of) " + YEAR + r" (?:was|were) " + EN_AMOUNT, "en"),
    (ENTITY + r" reported " + EN_AMOUNT + r" in " + METRIC + r" in " + YEAR, "en"),
    (ENTITY + r" paid " + EN_AMOUNT + r" in dividends in " + YEAR, "en"),
    (r"in (?:fy)?" + YEAR + r", " + ENTITY + r" reported " + METRIC + r" of " + SYMBOL_AMOUNT, "en"),
    (ENTITY + r"'s (?:fy)?" + YEAR + " " + METRIC + r" (?:was|were) " + SYMBOL_AMOUNT, "en"),
    (ENTITY + r"'s " + METRIC + r" (?P<time>in|at the end of) (?:fy)?" + YEAR + r" (?:was|were) " + SYMBOL_AMOUNT, "en"),
    (ENTITY + r"'s " + METRIC + r" (?:was|were) " + SYMBOL_AMOUNT + r" (?P<time>at the end of) (?:fy)?" + YEAR, "en"),
    (ENTITY + r" had " + SYMBOL_AMOUNT + r" in " + METRIC + r" (?P<time>at the end of) (?:fy)?" + YEAR, "en"),
    (ENTITY + r"'(?:in|nin|nun|un) " + YEAR + r"(?:'?(?:daki|deki|da|de|ta|te)| yilinda(?:ki)?| mali yilinda(?:ki)?| yili sonunda) "
     + METRIC + " " + TR_AMOUNT + r"(?:di|du|dir|dur)?", "tr"),
]
FORMS = [(re.compile(pattern), language) for pattern, language in FORMS]
NUM = re.compile(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
STATEMENT = re.compile(r"(?:consolidated )?(?:balance sheets?|income statements?|statements? of (?:financial position|cash flows|operations|income|earnings))")
EXCEPTIONS = (r"(?:par value(?: amounts| and share data)?|(?:share and )?per share (?:data|amounts)"
              r"|per share and share amounts)")
UNIT = re.compile(r"(?P<paren>\()?(?:(?P<currency>u\.s\. dollars|us dollars|usd|dollars|euros|pounds|\$) |amounts )?in "
                  r"(?P<scale>thousands|millions|billions)(?P<except>,? except "+EXCEPTIONS+r")?(?(paren)\))")
CONDITION = re.compile(r"\b(?:unless|only if|subject to|provided that|excluding|excluding the effects|except for|pro forma|unaudited|restated|adjusted|forecast|budget|projected|estimated)\b|[†‡*]")
DATE_LEAD = re.compile(r"(?:(?:for the |as of |at )?(?:(?:fiscal )?years? ended )?)?(?:january|february|march|april|may|june|july|august|september|october|november|december) \d{1,2},?")
MONTH_DAY = r"(?:january|february|march|april|may|june|july|august|september|october|november|december) \d{1,2},?"
DATED_COLUMNS = re.compile(r"(?:"+MONTH_DAY+r" (?:19|20)\d\d)(?: "+MONTH_DAY+r" (?:19|20)\d\d)+")
DATE_CAPTIONS = re.compile(MONTH_DAY+r"(?: "+MONTH_DAY+r")+")
SECTION = re.compile(r"(?:cash flows? from (?:operating|financing|investing) activities|"
                     r"adjustments to reconcile(?: (?:net income|net loss)(?: \(loss\))?)? to net cash(?: flows)? provided by operating activities|"
                     r"changes in (?:operating )?assets and liabilities|(?:current |non-current )?(?:assets|liabilities)|"
                     r"liabilities and (?:stockholders'|shareholders'|stockholders’|shareholders’) equity|other assets|operating expenses|revenue|cost of revenue):?")
GROUPS = {"actual":"actual", "budget":"budget", "forecast":"forecast",
          "gerceklesen":"actual", "butcelenen":"budget", "tahmini":"forecast"}


def parse(text):
    body = fold(text).rstrip(".")
    for pattern, language in FORMS:
        match = pattern.fullmatch(body)
        if not match:
            continue
        fields = match.groupdict()
        metric = fields.get("metric") or "dividends paid"
        first, _, rest = metric.partition(" ")
        group = GROUPS.get(first)
        if group:
            metric = rest
        num = fields["num"]
        if len(num) > 40:
            return None
        num = num.replace(",", "") if language == "en" else num.replace(".", "").replace(",", ".")
        with localcontext() as ctx:
            ctx.prec = 60
            amount = Decimal(num) * SCALES[fields["scale"]]
        return dict(kind="annual_financial_cell", statement=text, entity=fields["entity"],
                    row=ROW_NAMES.get(metric, metric), column=fields["year"], group=group,
                    year_end=fields.get("time") == "at the end of" or " yili sonunda " in body,
                    payment=fields.get("metric") is None or metric == "odenen temettu",
                    amount=amount, currency=fields["currency"])
    return None


def box(words):
    return [min(w[0] for w in words), min(w[1] for w in words),
            max(w[2] for w in words), max(w[3] for w in words)]


def midx(w):
    return (w[0]+w[2])/2


def year_lines(page):
    words = page.get_text("words")
    if len(words) > 15000:
        return []
    lines = []
    for w in sorted(words, key=lambda v: (v[1]+v[3])/2):
        cy = (w[1]+w[3])/2
        if not lines or cy - lines[-1][0] > min(2.3, (w[3]-w[1])*.28):
            lines.append((cy, []))
        lines[-1][1].append(w)
    result = []
    for _, line in lines:
        line.sort(key=lambda w: w[0])
        # Some forms print the statement title at the left and the issuer at
        # the right of the same baseline. Their native PDF line IDs survive.
        cut = next((i for i,w in enumerate(line) if w[5:7] != line[0][5:7]),len(line))
        if cut < len(line):
            left = fold(" ".join(w[4] for w in line[:cut]))
            right = fold(" ".join(w[4] for w in line[cut:]))
            if STATEMENT.fullmatch(left) and re.search(r"\b(?:inc\.?|incorporated|company|corporation|subsidiary companies|subsidiaries)$",right):
                result.extend([(right,line[cut:]),(left,line[:cut])])
                continue
        result.append((fold(" ".join(w[4] for w in line)), line))
    return result


def issuer_name(name):
    name = re.sub(r"[.,]", "", fold(name))
    return re.sub(r"(?: (?:incorporated|inc|corporation|corp|company|co|plc|ltd))+$", "", name.removeprefix("the "))


def metric_key(name):
    # Printed financial row labels often put the adjective after a comma.
    name = fold(name)
    return "net " + name[:-5] if name.endswith(", net") else name


SHARED_DATE = re.compile(r"("+MONTH_DAY+r") ((?:19|20)\d\d) and ((?:19|20)\d\d)")


def full_dates(caption):
    shared = SHARED_DATE.fullmatch(caption)
    if shared:
        return [shared[1]+" "+shared[2],shared[1]+" "+shared[3]]
    if DATED_COLUMNS.fullmatch(caption):
        return re.findall(MONTH_DAY+r" (?:19|20)\d\d", caption)
    return []


def audited_issuer(page, head, dates, entity):
    """Require a recent auditor's statement naming this balance sheet and its dates."""
    expected_dates = full_dates(dates)
    if not expected_dates or "balance sheets" not in head:
        return None
    for index in range(page.number-1,max(-1,page.number-4),-1):
        previous = page.parent[index]
        body = " ".join(previous.get_text().split())
        if "report of independent registered public accounting firm" not in fold(body):
            continue
        pattern = r"we have audited the accompanying "+re.escape(head)+r" of (.{1,100}?) (?:and (?:its )?subsidiaries )?(?:\([^)]{1,70}\) )?as of ([^;.]{5,100})"
        for hit in re.finditer(pattern,body,re.I):
            date_pair = re.findall(MONTH_DAY+r" (?:19|20)\d\d", fold(hit[2]))
            shared = SHARED_DATE.match(fold(hit[2]))
            if shared:
                date_pair = full_dates(shared[0])
            if date_pair != expected_dates or issuer_name(hit[1]) != issuer_name(entity):
                continue
            rects = previous.search_for(hit[1])
            if rects:
                return dict(page=index+1,rect=normalized(rects[0],previous))
    return None


def numerator(word):
    text = word[4]
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    if NUM.fullmatch(text) and len(text) <= 38:
        return Decimal(text.replace(",", ""))
    return None


def prior_row_has_amount(words, header, spacing):
    for word in words:
        token = word[4].lstrip("$€£").strip("()")
        if NUM.fullmatch(token) or token in ("—","–"):
            if any(abs(midx(word)-midx(h)) < spacing/2 for h in header):
                return True
    return False


def continued_prior_row(words, following, header, spacing):
    if not following:
        return False
    text, second = following
    return (words[0][5] == second[0][5] and second[0][6] == words[0][6]+1
            and abs(words[0][0]-second[0][0]) < 3
            and re.match(r"(?:and (?:[$(]?\d)|respectively\b)", text) is not None
            and "respectively" in text and prior_row_has_amount(second,header,spacing))


def column_currency(lines, header, column, spacing):
    # Accounting tables often left-align the symbol and right-align the
    # amount. Bind the symbol to its following value before assigning a year.
    observed = {}
    for _,words in lines:
        indexed = [(i,w) for i,w in enumerate(words) if numerator(w) is not None]
        if len(indexed) < len(header):
            continue
        indexed = indexed[-len(header):]
        if any(abs(midx(v)-midx(h)) >= spacing/2 for (_,v),h in zip(indexed,header)):
            continue
        i,value = indexed[column]
        if i and words[i-1][4] in ("$","€","£") and 0 <= value[0]-words[i-1][2] < spacing:
            symbol = words[i-1]
            observed[symbol[4]] = symbol
    if len(observed)==1:
        symbol = next(iter(observed.values()))
        return {"$":"dollars","€":"euros","£":"pounds"}[symbol[4]],symbol
    return None,None


def normalized(region, page):
    return [region[0]/page.rect.width, region[1]/page.rect.height,
            region[2]/page.rect.width, region[3]/page.rect.height]


def resolve(q, page, lines, quote):
    # Only an attested physical row can trigger this path. Preserve normal
    # prose verification when a financial sentence cites a narrative passage.
    row_hits = []
    for i, (text, words) in enumerate(lines):
        if text == fold(quote):
            start = next((n for n,w in enumerate(words) if numerator(w) is not None or w[4] == "$"), len(words))
            if start < len(words) and start and len(words)-start >= 2:
                row_hits.append((i, start))
    if len(row_hits) != 1:
        return None
    index, start = row_hits[0]
    words = lines[index][1]
    anchor = box(words)
    proof = dict(kind=q["kind"], statement=q["statement"], observed="", verdict="insufficient",
                 reason="table_row_label_unresolved", anchor_boxes=[anchor], boxes=[])
    if metric_key(" ".join(w[4] for w in words[:start])) != metric_key(q["row"]):
        return proof
    proof["reason"] = "table_value_columns_unresolved"
    cells = [w for w in words[start:] if w[4] != "$"]
    if len(cells)<2 or any(numerator(w) is None for w in cells):
        return proof
    titles = [i for i,(text,_) in enumerate(lines[:index]) if STATEMENT.fullmatch(text)]
    proof["reason"] = "table_statement_scope_unresolved"
    if not titles:
        return proof
    title = titles[-1]
    if q["year_end"] and not re.search(r"balance sheet|financial position",lines[title][0]):
        return proof
    governing = lines[title+1:index]
    name_below = None
    if governing:
        label,ws = governing[0]
        if re.search(r"\b(?:inc\.?|incorporated|corporation|company|subsidiaries|subsidiary companies)$",label):
            name_below = (label,ws)
            governing = governing[1:]
    units = []
    for label,ws in governing:
        note = UNIT.match(label)
        if note and (not label[note.end():].strip() or re.fullmatch(r"(?: (?:19|20)\d\d)+",label[note.end():])):
            units.append((label,[w for w in ws if not re.fullmatch(r"(?:19|20)\d\d",w[4])],note))
    proof["reason"] = "table_unit_unresolved"
    if len(units) != 1:
        if any((m:=UNIT.match(t)) and re.fullmatch(r" \(note \d+\)",t[m.end():]) for t,_ in governing):
            proof["reason"]="table_unit_note_unresolved"
        return proof
    unit_label, unit_words, unit = units[0]
    # Only a whole recognized scale note has an understood exception.
    proof["reason"] = "table_qualification_unresolved"
    if re.search(r"\b(?:per share|number of|shares outstanding|weighted.average shares|units sold|employees|ratio|percentage|percent|rate)\b", q["row"]):
        return proof
    if unit["except"] and re.search(r"\b(?:par|share|shares|stock)\b", q["row"]):
        return proof
    group_lines = [(i,ws) for i,(t,ws) in enumerate(governing) if all(fold(w[4]) in {"actual","budget","forecast"} for w in ws)]
    if len(group_lines)>1 or bool(q["group"])!=bool(group_lines):
        return proof
    group_index, group_words = group_lines[0] if group_lines else (-1,[])
    if any(CONDITION.search(t) or re.search(r"\b(?:unless|except)\b",t) for i,(t,_) in enumerate(governing)
           if t != unit_label and i != group_index):
        return proof
    if index+1 < len(lines) and re.match(r"(?:unless|except|only|for |excluding|provided that|subject to|if |net of|per share)\b",lines[index+1][0]):
        return proof
    proof["reason"] = "table_year_column_unresolved"
    headers = []
    header_index = None
    for i,(text, ws) in enumerate(governing):
        sequence = re.search(r"(?<!\S)(?:19|20)\d\d(?: (?:19|20)\d\d)+$",text)
        full_dates = DATED_COLUMNS.fullmatch(text)
        if not sequence and not full_dates:
            continue
        prefix = "" if full_dates else text[:sequence.start()].strip()
        if prefix and not (UNIT.fullmatch(prefix) or DATE_LEAD.fullmatch(prefix)):
            return proof
        ws = [w for w in ws if re.fullmatch(r"(?:19|20)\d\d", w[4])]
        if len(ws) != len(cells) or (not group_words and len({w[4] for w in ws}) != len(cells)):
            return proof
        spacing = min(midx(b)-midx(a) for a,b in zip(ws,ws[1:]))
        if not all(abs(midx(h)-midx(v)) < spacing/2 for h,v in zip(ws,cells)):
            return proof
        headers.append(ws)
        header_index = i
    if len(headers)!=1 or q["column"] not in [w[4] for w in headers[0]]:
        return proof
    proof["reason"] = "table_qualification_unresolved"
    audit_caption = governing[header_index][0]
    for i,(text,ws) in enumerate(governing):
        if text == unit_label or i in (header_index,group_index) or DATE_LEAD.fullmatch(text) or DATE_CAPTIONS.fullmatch(text):
            continue
        shared = SHARED_DATE.fullmatch(text)
        if i < header_index and shared and [shared[2],shared[3]] == [w[4] for w in headers[0]]:
            audit_caption = text
            continue
        if i < header_index or (not SECTION.fullmatch(text) and not prior_row_has_amount(ws,headers[0],spacing)
                                and not continued_prior_row(ws, governing[i+1] if i+1<len(governing) else None,headers[0],spacing)):
            return proof
    header = headers[0]
    columns = [i for i,w in enumerate(header) if w[4]==q["column"]]
    group_word = None
    if group_words:
        # Equal repeated year sequences establish leaf spans. Each group's
        # printed name must be centred over its own span, independently of value.
        if group_index!=header_index-1 or len(header)%len(group_words) or len({fold(w[4]) for w in group_words})!=len(group_words):
            return proof
        width=len(header)//len(group_words)
        pattern=[w[4] for w in header[:width]]
        if len(set(pattern))!=width:
            return proof
        selected=[]
        for g,word in enumerate(group_words):
            leaves=header[g*width:(g+1)*width]
            if [w[4] for w in leaves]!=pattern or abs(midx(word)-(midx(leaves[0])+midx(leaves[-1]))/2)>=spacing/2:
                return proof
            if fold(word[4])==q["group"]:
                group_word=word
                selected=[i for i in columns if i//width==g]
        columns=selected
    if len(columns)!=1:
        return proof
    column = columns[0]
    h, v = header[column], cells[column]
    proof["observed"] = v[4]
    proof["reason"] = "table_currency_unresolved"
    currency = unit["currency"]
    currency_word = None
    if not currency:
        # An unmarked count or ratio in a financial report does not inherit
        # monetary units solely from a nearby dollar sign.
        if re.search(r"\b(?:revenue|cost|cash|dividends|liabilities|assets|income|expenses?|earnings|debt|profit|inventories)\b",q["row"]):
            currency,currency_word = column_currency(lines[title+1:index+1],header,column,spacing)
    currency = {"$":"dollars","us dollars":"dollars","u.s. dollars":"dollars","usd":"dollars"}.get(currency,currency)
    if currency != {"dolar":"dollars","euro":"euros","avro":"euros","sterlin":"pounds",
                    "$":"dollars","€":"euros","£":"pounds"}.get(q["currency"],q["currency"]):
        return proof
    # The issuer must be printed as the heading of this statement. A bare
    # Item 8 statement in a 10-K can inherit the registrant on its cover.
    proof["reason"] = "table_issuer_unresolved"
    preceding = [(i,t,ws) for i,(t,ws) in enumerate(lines[:title]) if t != "table of contents" and not t.isdecimal()]
    if name_below:
        preceding.append((title+1,*name_below))
    issuer_rect = None
    if preceding:
        _, name, ws = preceding[-1]
        name = re.sub(r" and (?:its )?subsidiar(?:ies|y companies)$", "", name)
        if issuer_name(name) == issuer_name(q["entity"]):
            issuer_rect = (page.number+1, normalized(box(ws),page))
        elif re.search(r"\bitem 8\b", " ".join(t for _,t,_ in preceding[-3:])) and "financial statements and supplementary data" in name:
            cover = page.parent[0]
            cover_text = cover.get_text()
            company = re.search(r"(?im)commission file (?:number|no\.?)\s*:?\s*[\d-]+[ \t]*\n(?:[_ \t]*\n)*([^\n]+)",cover_text)
            if "FORM 10-K" in cover_text.upper() and company and issuer_name(company[1]) == issuer_name(q["entity"]):
                rects = cover.search_for(company[1].strip())
                if rects:
                    issuer_rect = (1, normalized(rects[0],cover))
    elif found := audited_issuer(page,lines[title][0],audit_caption,q["entity"]):
        issuer_rect = (found["page"],found["rect"])
    if not issuer_rect:
        return proof
    evidence = {"row":box(words[:start]), "year":box([h]), "value":box([v]), "unit":box(unit_words)}
    if group_word:
        evidence["column_group"]=box([group_word])
    if currency_word:
        evidence["currency"]=box([currency_word])
    regions = {k:dict(page=page.number+1, rect=normalized(b,page)) for k,b in evidence.items()}
    regions["issuer"] = dict(page=issuer_rect[0],rect=issuer_rect[1])
    with localcontext() as ctx:
        ctx.prec = 60
        amount = numerator(v) * SCALES[unit["scale"][:-1]]
    if q["payment"] and q["row"]=="dividends paid" and amount<0:
        amount = amount.copy_abs()
    proof.update(verdict="supports" if amount==q["amount"] else "contradicts", reason=None,
                 boxes=[reg["rect"] for reg in regions.values() if reg["page"]==page.number+1],
                 cells=regions, column=q["column"], row=q["row"], unit=unit.group())
    return proof
