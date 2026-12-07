"""Fail closed on Tcl return codes hidden by OpenROAD Design.evalTclString.

Design.cc:136-145 returns Tcl_GetStringResult without checking Tcl_Eval.
Hex framing preserves multiline/unicode/error options without Tcl interpolation.
"""
import json
from pathlib import Path


def wrapper(script):
    encoded = script.encode('utf-8').hex()
    return ('set acg_checked_code [catch [encoding convertfrom utf-8 '
            '[binary decode hex {' + encoded + '}]] acg_checked_value acg_checked_options]\n'
            'list ACG_CHECKED_TCL_V1 $acg_checked_code '
            'r:[binary encode hex [encoding convertto utf-8 $acg_checked_value]] '
            'o:[binary encode hex [encoding convertto utf-8 $acg_checked_options]]')


def evaluate(design, script, evidence=None):
    raw = design.evalTclString(wrapper(script))
    fields = raw.split()
    if len(fields) != 4 or fields[0] != 'ACG_CHECKED_TCL_V1' or not fields[2].startswith('r:') or not fields[3].startswith('o:'):
        raise ValueError('missing/malformed checked Tcl completion')
    try:
        code = int(fields[1])
        value, options = (bytes.fromhex(s[2:]).decode('utf-8') for s in fields[2:])
    except (ValueError, UnicodeError) as error:
        raise ValueError('malformed checked Tcl result') from error
    result = dict(schemaVersion='acg.checked-tcl-eval.v1', returnCode=code, result=value, options=options)
    if evidence is not None:
        target = Path(evidence)
        with target.open('x') as stream:
            stream.write(json.dumps(result, indent=2) + '\n')
    if code != 0:
        raise RuntimeError('Tcl evaluation failed (code %d): %s\n%s' % (code, value, options))
    return value
