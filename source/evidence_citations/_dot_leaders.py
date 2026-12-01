"""Match variable-length printed leaders only at the stub of a numerical table row."""
import re

from ._legacy import citation_surface_index

# The space before the number belongs to the separator. A period attached to
# a digit, including the leading period in .50, belongs to the number.
# Leaders are runs of periods, middle dots, ellipses or underscores; some
# producers print them with asterisks, which then form a run of four or more.
_LEAD = r"[.·…_*]"
_DOTS = _LEAD + r"(?: *" + _LEAD + r"){2,}"
# A label may end with a letter or with a footnote reference such as "(2)".
_LABEL = re.compile(r"^(.+?)(?<=[^\W_]|\)) *" + _DOTS + r"$")
_LEADER_WORD = re.compile(r"\.+|[.·…_*]{4,}")


def leader(text):
    """A word that consists only of leader characters (a single period counts as one leader dot)."""
    return bool(text) and _LEADER_WORD.fullmatch(text) is not None
# The first entry after a leader: a number (possibly negative in parentheses
# or preceded by a currency symbol printed as its own word) or a dash for a
# missing value.
_NUMBER = re.compile(r"[+−-]?\(?[€$£]?\(?(?:\d|\.\d)|[€$£]$|[—–-]$")
_HAS_LEADER = re.compile(r"[.·…_*](?:\s*[.·…_*]){2}")


def stub(text):
    label = _LABEL.fullmatch(text)
    return label[1] if label and (label[1][-1].isalpha() or label[1][-1] == ")") else None


def loose(escaped):
    """Let a regex built from printed words accept typographic spaces either way.

    Spaces between a currency symbol and an amount, after an opening
    parenthesis and before a closing parenthesis or percent sign carry no
    content; a quotation may print them or not.
    """
    space = re.escape(" ")
    for symbol in "€$£(":
        escaped = escaped.replace(re.escape(symbol) + space, re.escape(symbol) + " ?")
    for symbol in ")%":
        escaped = escaped.replace(space + re.escape(symbol), " ?" + re.escape(symbol))
    return escaped


def label_hits(words, label, occurrences, surface):
    """Keep all literal alternatives, and bind complete leader runs on the stub line."""
    requested = surface(label)
    if not requested:
        return []
    clean = stub(requested) or requested
    hits = []
    literal = occurrences(words, clean)
    for ids in literal:
        last = ids[-1]
        end = last + 1
        while (end < len(words) and words[end][5:7] == words[last][5:7] and leader(words[end][4])):
            end += 1
        if end == last+1:
            if clean == requested:
                hits.append(ids)
            continue
        candidate = tuple(range(ids[0],end))
        if stub(surface(" ".join(words[i][4] for i in candidate))) == clean:
            hits.append(candidate)
        elif clean == requested:
            hits.append(ids)
    # A PDF may encode the leader as part of the last word.
    # Preserve the same index space when a producer joins the last word
    # and the dots in one token. Match the whole base label, not a prefix.
    # The same holds for a single period printed against the last word
    # ("yield."), the first dot of a leader or a closing full stop of the label.
    tokens = clean.split()
    for end, word in enumerate(words):
        text = surface(word[4])
        joined = re.search(_LEAD + r"{3,}$", word[4]) and stub(text) == tokens[-1]
        period = text.endswith(".") and not tokens[-1].endswith(".") and text.rstrip(".") == tokens[-1]
        if not (joined or period):
            continue
        start = end + 1 - len(tokens)
        if start >= 0 and [surface(w[4]) for w in words[start:end]] == tokens[:-1]:
            hit = tuple(range(start, end+1))
            if hit not in hits:
                hits.append(hit)
    return hits


def row_pattern(words, label_ids, row_ids, quote):
    """Return a literal-row matcher after validating the physical leader boundary."""
    # PDF word order is reading order, also for a label wrapped over lines.
    label_ids = sorted(label_ids)
    label = [words[i] for i in label_ids]
    printed = citation_surface_index(" ".join(w[4] for w in label))[0]
    clean = stub(printed)
    if clean is None and printed.endswith(".") and not printed.endswith(".."):
        # A single full stop printed against the last word of the label.
        clean = printed[:-1].rstrip()
        if not clean or not (clean[-1].isalpha() or clean[-1] == ")"):
            return None
    if clean is None:
        return None
    tail_ids = sorted(set(row_ids)-set(label_ids), key=lambda i:words[i][0])
    if not tail_ids:
        return None
    first = words[tail_ids[0]]
    if not _NUMBER.match(first[4]):
        return None
    # The entries must start on the baseline of the last label line.
    height = first[3]-first[1]
    if abs((first[1]+first[3])/2 - (label[-1][1]+label[-1][3])/2) > .5*height:
        return None
    # A gap is needed only where a leading decimal point could be read as the
    # last leader dot (".50"); a digit, sign, parenthesis or currency is not.
    if first[4].startswith(".") and first[0] - label[-1][2] < .5*(first[3]-first[1]):
        return None
    tail = citation_surface_index(" ".join(words[i][4] for i in tail_ids))[0]
    escaped = loose(re.escape(tail))
    pattern = re.compile(r"(?<!\w)" + re.escape(clean) + r"(?: *" + _DOTS + r"|\.)? "
                         + escaped + r"(?![\w.,]\d|\w)")
    return pattern if pattern.fullmatch(citation_surface_index(quote)[0]) else None


def resolve(core, pdf, indexed, quote, context, indexes, requested, highlight, proof):
    if not proof or proof["kind"] not in ("table","table_projection"):
        return []
    physical = proof["row_text"] if proof["kind"]=="table_projection" else proof["spec"]["relation"]["row"]
    if not _HAS_LEADER.search(physical):
        return []
    from ._physical_relations import parse_statement
    from ._row_projection import bounds, centre, occurrences, surface, word_frame
    from ._runtime import fitz
    from ._pdf_text import page_views
    from ._context import remember_physical_context
    from statistics import median

    n = proof["page"]
    if requested not in (None,n) or any(surface(s)!=surface(quote) for s in (context,highlight) if s):
        return []
    page = pdf[n-1]
    raw = page.get_text("words")
    words = raw
    displayed = raw
    width,height = page.rect.width,page.rect.height
    if proof["kind"]=="table_projection":
        cert=proof["certificate"]
        labels,values=set(cert["row_words"]),set(cert["value_words"])
        if page.rotation:
            words=word_frame(raw,fitz.Matrix(cert["reading_rotation"]))
            displayed=word_frame(raw,page.rotation_matrix)
    else:
        layout=proof["spec"]["layout"]
        def members(cell):
            x,y,u,v=cell["region"]
            return {i for i,w in enumerate(words) if x<=centre(w)[0]/width<=u and y<=centre(w)[1]/height<=v}
        labels,values=members(layout["row"]),members(layout["value"])
    if not labels or not values or labels & values:
        return []
    label_text=" ".join(words[i][4] for i in sorted(labels))
    clean = stub(surface(label_text))
    query = parse_statement(proof["statement"])
    if clean is None or not query or (stub(surface(query["row"])) or surface(query["row"])) != clean:
        return []
    rows=[]
    for ids in label_hits(words,label_text,occurrences,surface):
        y=median(centre(words[i])[1] for i in ids)
        h=median(words[i][3]-words[i][1] for i in ids)
        row={i for i,w in enumerate(words) if abs(centre(w)[1]-y)<=.48*h}
        right = bounds(words,ids)[2]
        if any(words[i][0]<right-.02*h for i in row-set(ids)):
            continue
        pattern=row_pattern(words,ids,row,quote)
        if pattern is not None:
            rows.append((set(ids),row,pattern))
    if len(rows)!=1:
        return []
    ids,row,pattern=rows[0]
    if ids!=labels or not values.issubset(row):
        return []
    if n not in indexes:
        indexes[n]=core["citation_pdf_index"](page)
    variants={m[0] for _,(text,_) in page_views(indexes[n]) for m in pattern.finditer(text)}
    authorized=[indexed["raw"][s["start"]:s["end"]] for s in indexed["segments"] if s["page"]==n]
    hits=[]
    for actual in variants:
        for hit in core["citation_pdf_matches"](page,actual,actual,indexes[n]):
            covered={i for i,w in enumerate(displayed) if any(
                x<=centre(w)[0]/width<=u and y<=centre(w)[1]/height<=v for x,y,u,v in hit["rects"])}
            if covered==row:
                hits.append((actual,hit))
            elif covered:
                return []
    if len(hits)!=1:
        return []
    actual,hit=hits[0]
    for segment in authorized:
        text,offsets=citation_surface_index(segment)
        matches=core["citation_surface_occurrences"](text,actual)
        if len(matches)==1:
            start,end=matches[0]
            literal=segment[offsets[start]:offsets[end-1]+1]
            spans=[dict(page=n,quote=literal,context=literal,rects=hit["rects"],text_order=hit["text_order"])]
            remember_physical_context(core,pdf,spans,indexes)
            return spans
    return []
