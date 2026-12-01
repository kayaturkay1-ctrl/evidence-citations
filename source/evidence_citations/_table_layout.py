"""Verify explicit cell geometry, hierarchical headers and page continuations.

Cell regions are trusted application annotations, never inferred from a model's
citation JSON. Every declared fragment is still located in the physical PDF.
"""
from collections import Counter
import re


def _inside(rect, region, epsilon=1e-7):
    return region[0]-epsilon<=rect[0]<rect[2]<=region[2]+epsilon and region[1]-epsilon<=rect[1]<rect[3]<=region[3]+epsilon


def verify_layout(core, spec, spans, indexes, pdf, report):
    layout, rel = spec.layout, spec.relation
    normalize = lambda text: core['citation_surface_index'](text)[0]
    boxes = {}
    page_words = {}
    def locate(name, cell, expected):
        if cell.page>pdf.page_count: return 'table_page_mismatch'
        page=pdf[cell.page-1]
        if page.rotation: return 'table_rotation_unsupported'
        if cell.page not in indexes: indexes[cell.page]=core['citation_pdf_index'](page)
        fragments=cell.parts or (expected,)
        if normalize(' '.join(fragments))!=normalize(expected):
            return 'table_fragment_text_mismatch'
        found, previous = [], None
        for fragment in fragments:
            matches=core['citation_pdf_matches'](page,fragment,'',indexes[cell.page])
            matches=[m['rects'] for m in matches if m['rects'] and all(_inside(r,cell.region) for r in m['rects'])]
            if len(matches)!=1: return 'table_'+name+'_ambiguous_or_missing'
            rects=matches[0]
            bound=(min(r[0] for r in rects),min(r[1] for r in rects),max(r[2] for r in rects),max(r[3] for r in rects))
            # Adjacent printed lines can have overlapping font ascender boxes.
            # Their vertical centres must still advance in reading order.
            if previous and bound[1]+bound[3] <= previous[1]+previous[3]:
                return 'table_fragment_order_mismatch'
            previous=bound;found.extend(rects)
        # Matching a fragment inside a large cell is not proof that its
        # qualifiers were retained. Require all word-bearing cell content.
        # Fragment order and literal locations are checked separately above.
        if cell.page not in page_words:
            page_words[cell.page] = page.get_text('words')
        w,h = page.rect.width,page.rect.height
        x0,y0,x1,y1 = cell.region
        physical = ' '.join(word[4] for word in page_words[cell.page]
                            if x0 <= (word[0]+word[2])/(2*w) <= x1
                            and y0 <= (word[1]+word[3])/(2*h) <= y1)
        tokens = lambda text: Counter(re.findall(r'\w+|[%€$£₺]', normalize(text)))
        if tokens(physical) != tokens(expected):
            report['incomplete_cell'] = name
            return 'table_cell_text_incomplete'
        if name == 'value':
            # A box cut through a physical value line must not erase a suffix.
            # Row/header words may share that PDF line, but their geometry and
            # complete text have already been checked before the value cell.
            words = page_words[cell.page]
            center = lambda word: ((word[0]+word[2])/(2*w), (word[1]+word[3])/(2*h))
            inside = lambda word, region: (region[0] <= center(word)[0] <= region[2]
                                           and region[1] <= center(word)[1] <= region[3])
            lines = {word[5:7] for word in words if inside(word, cell.region)}
            others = [part.region for part in (layout.row,layout.column) if part.page == cell.page]
            omitted = ' '.join(word[4] for word in words if word[5:7] in lines
                               and not inside(word, cell.region)
                               and not any(inside(word, region) for region in others))
            if tokens(omitted):
                report['incomplete_cell'] = name
                return 'table_cell_text_incomplete'
        report['cells'][name]=found
        report.setdefault('cell_pages',{})[name]=cell.page
        boxes[name]=(min(r[0] for r in found),min(r[1] for r in found),max(r[2] for r in found),max(r[3] for r in found))
        return None
    if not any(span['page']==spec.page for span in spans): return 'table_page_mismatch'
    # Boxes outside an authorized table region cannot borrow another table's label.
    all_cells=(layout.row,layout.column,layout.value)+layout.column_groups+layout.footnotes
    pages={cell.page for cell in all_cells}
    if any(not _inside(cell.region,spec.region) for cell in all_cells if cell.page==spec.page):
        return 'table_cell_outside_region'
    if len(pages)>1:
        chain={cell.page:cell for cell in layout.continuations}
        if set(chain)!=set(range(min(pages),max(pages)+1)):
            return 'table_continuation_chain_incomplete'
        for page,cell in sorted(chain.items()):
            reason=locate('continuation-'+str(page),cell,layout.continuation_label)
            if reason: return reason
        for cell in all_cells:
            if not _inside(cell.region,chain[cell.page].region):
                return 'table_cell_outside_continuation_region'
        report['continuation_pages']=sorted(chain)
    for name,cell,expected in [('row',layout.row,rel.row),('column',layout.column,rel.column),('value',layout.value,rel.value)]:
        reason=locate(name,cell,expected)
        if reason: return reason
    value=boxes['value'];center=((value[0]+value[2])/2,(value[1]+value[3])/2)
    row=layout.row.region;column=layout.column.region
    if not row[1]<=center[1]<=row[3] or row[2]>value[0]: return 'table_row_alignment_mismatch'
    if not column[0]<=center[0]<=column[2]: return 'table_column_alignment_mismatch'
    last_header = report['cells']['column'][-1]
    first_value = report['cells']['value'][0]
    if layout.column.page>spec.page or (layout.column.page==spec.page and last_header[1]+last_header[3]>=first_value[1]+first_value[3]):
        return 'table_header_order_mismatch'
    # Merged parent headers must contain the leaf column's entire horizontal box.
    child=layout.column
    for index in reversed(range(len(layout.column_groups))):
        cell=layout.column_groups[index]
        reason=locate('group-'+str(index),cell,rel.column_groups[index])
        if reason: return reason
        if cell.page!=child.page or not cell.region[0]<=child.region[0]<child.region[2]<=cell.region[2]:
            return 'table_group_column_mismatch'
        child_name='column' if index==len(layout.column_groups)-1 else 'group-'+str(index+1)
        if boxes['group-'+str(index)][3]>=boxes[child_name][1]: return 'table_group_order_mismatch'
        child=cell
    if rel.unit and not any(core['citation_literal_span'](text,rel.unit) for text in (rel.column,rel.value)+rel.column_groups):
        return 'table_unit_not_bound_to_header_or_value'
    for i,(cell,text) in enumerate(zip(layout.footnotes,rel.footnotes)):
        reason=locate('footnote-'+str(i),cell,text)
        if reason: return reason
        if cell.page<spec.page or (cell.page==spec.page and boxes['footnote-'+str(i)][1]<=value[1]):
            return 'table_footnote_missing_or_misplaced'
    # A multi-line value can have its bounding-box center in the whitespace
    # between lines. Require coverage of each actual value fragment instead.
    quote_rects = [rect for span in spans if span['page']==spec.page for rect in span['rects']]
    if not all(any(_inside(fragment, rect, epsilon=1e-6) for rect in quote_rects)
               for fragment in report['cells']['value']):
        return 'table_value_outside_quote'
    report['verified']=True
    report['method']='explicit-cell-layout'
    report['complete_cell_text']=True
    report['column_heading']=rel.column
    return None


def layout_quote_resolver(core, checks):
    """Use an authorized value-cell region to disambiguate equal printed values."""
    def resolve(pdf,indexed,quote,context,indexes,requested_page,highlight,entry):
        from .claims import TableEvidence
        data=checks.get(entry.get('record_id'))
        spec=TableEvidence(**data) if data is not None else None
        if spec is None or spec.layout is None:
            return core['citation_resolve_quote'](pdf,indexed,quote,context,indexes,requested_page,highlight)
        cell=spec.layout.value
        surface = core['citation_surface_index']
        value_only = surface(highlight or quote)[0] == surface(spec.relation.value)[0]
        original=core['citation_pdf_matches']
        def matches(page,*args,**kwargs):
            if page.number+1!=cell.page: return []
            values=original(page,*args,**kwargs)
            if value_only:
                return [value for value in values if value['rects']
                        and all(_inside(r,cell.region) for r in value['rects'])]
            x0,y0,x1,y1=cell.region
            return [value for value in values if all(_inside(r,spec.region) for r in value['rects'])
                    and any(min(x1,r[2])>max(x0,r[0]) and min(y1,r[3])>max(y0,r[1]) for r in value['rects'])]
        core['citation_pdf_matches']=matches
        previous=core.get('_location_hint')
        core['_location_hint']=(cell.page,cell.region,spec.region)
        try:
            spans=core['citation_resolve_quote'](pdf,indexed,quote,context,indexes,requested_page,highlight)
            from ._context import remember_physical_context
            remember_physical_context(core,pdf,spans,indexes)
            return spans
        finally:
            core['citation_pdf_matches']=original
            core['_location_hint']=previous
    return resolve
