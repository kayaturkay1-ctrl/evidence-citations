"""Bounded request-local memoization around unchanged legacy functions."""
from collections import OrderedDict
from copy import deepcopy


def install_job_cache(core, diagnostics):
    occurrences, locations = OrderedDict(), OrderedDict()
    counts={'occurrence_queries':0,'occurrence_cache_hits':0,'location_queries':0,'location_cache_hits':0}
    original_occurrences=core['citation_surface_occurrences']
    original_resolve=core['citation_resolve_quote']
    retained=0
    def find(haystack,needle):
        nonlocal retained
        counts['occurrence_queries']+=1
        key=(haystack,needle)
        if key in occurrences:
            counts['occurrence_cache_hits']+=1;occurrences.move_to_end(key)
            return occurrences[key]
        result=original_occurrences(haystack,needle)
        # Lists with many repetitions are not retained. Total positions are bounded.
        if len(result)<=4096:
            while occurrences and (len(occurrences)>=256 or retained+len(result)>16384):
                _,old=occurrences.popitem(last=False);retained-=len(old)
            occurrences[key]=result;retained+=len(result)
        return result
    def resolve(pdf,indexed,quote,context,page_indexes,requested_page=None,highlight=None):
        counts['location_queries']+=1
        key=(id(indexed),quote,context,requested_page,highlight,core.get("_location_hint"))
        if key in locations:
            counts['location_cache_hits']+=1;locations.move_to_end(key)
            return deepcopy(locations[key])
        result=original_resolve(pdf,indexed,quote,context,page_indexes,requested_page,highlight)
        if len(locations)>=256: locations.popitem(last=False)
        locations[key]=deepcopy(result)
        return result
    core['citation_surface_occurrences']=find
    core['citation_resolve_quote']=resolve
    diagnostics['request_cache']=counts
