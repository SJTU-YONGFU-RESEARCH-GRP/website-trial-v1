"""Diagnostic-only Liberty merge: exact cell/template bodies, no invented tables."""
import re
from support_role_resolver import lib_groups
from measured_characterization_v1 import check_library_context

def merge_research(sources):
    if not sources:raise ValueError('nonempty exact sources required')
    base=sources[0];prefix=re.split(r'\bcell\s*\(',base,maxsplit=1)[0]
    # Retain one common unit/threshold header, collecting exact group bodies below.
    start=prefix.index('{')+1
    stop=re.search(r'\b(?:lu_table_template|power_lut_template)\s*\(',prefix)
    header=prefix[start:stop.start() if stop else len(prefix)]
    groups={kind:{} for kind in ('lu_table_template','power_lut_template','cell')}
    for text in sources:
        for kind,items in groups.items():
            for name,body in lib_groups(text,kind).items():
                if name in items and items[name]!=body:
                    raise ValueError('conflicting duplicate '+kind+': '+name)
                items[name]=body
    result='/* Structural CTS diagnostic only; no timing/PPA qualification. */\nlibrary (cts_diagnostic) {'+header
    for kind,items in groups.items():
        for name,body in items.items():result+='\n  '+kind+' ('+name+') {'+body+'}\n'
    result+='}\n'
    for text in sources:
        if 'nom_voltage' in text and 'scan_nldm' in text:check_library_context(result,text)
    for text in sources:
        for kind in groups:
            if any(lib_groups(result,kind).get(n)!=b for n,b in lib_groups(text,kind).items()):
                raise ValueError('merged parsed body changed')
    return result
