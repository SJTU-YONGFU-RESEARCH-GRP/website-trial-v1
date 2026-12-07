"""Administrator-pinned official reference provenance, never measured characterization.

The caller must authenticate the registry independently of candidate evidence. This
module checks the selected source bytes and real nominal Liberty conditions; it
does not authenticate upstream distribution signatures or qualify research cells.
"""
import hashlib
import math
import re
from decimal import Decimal
from research_admission import checked
from support_role_resolver import lib_groups, attr


def exact(value, keys, label):
    if type(value) is not dict or set(value) != set(keys):
        raise ValueError('invalid official ' + label)
    return value


def read(ref):
    raw = checked(ref).read_bytes()
    if hashlib.sha256(raw).hexdigest() != ref['sha256']:
        raise ValueError('official source changed')
    return raw


def verify_official_source(record, plan, branch, scope):
    r = exact(record, ('id', 'kind', 'branch', 'selectedLiberty', 'expected'), 'record')
    if branch != 'reference' or r['branch'] != 'reference' or r['kind'] != 'official-library-provenance.v1':
        raise ValueError('official source authority is reference-only')
    if not isinstance(r['id'], str) or not r['id'] or r['selectedLiberty'] != plan['branches']['reference']['liberty']:
        raise ValueError('official selected reference differs')
    e = exact(r['expected'], ('sourceLiberty', 'pdk', 'condition'), 'expectation')
    pdk = exact(e['pdk'], ('provider', 'version', 'upstreamCommit', 'inventory'), 'PDK provenance')
    if any(type(pdk[k]) is not str or not pdk[k].strip() or len(pdk[k]) > 256 for k in ('provider', 'version')):
        raise ValueError('official provider/version required')
    if type(pdk['upstreamCommit']) is not str or not re.fullmatch(r'[a-fA-F0-9]{7,64}', pdk['upstreamCommit']):
        raise ValueError('official upstream commit required')
    condition = exact(e['condition'], ('processCorner', 'temperatureC', 'vddV', 'vssV'), 'condition')
    if condition != scope['condition'] or type(condition['processCorner']) is not str or not condition['processCorner']:
        raise ValueError('official scoped condition differs')
    if any(type(condition[k]) not in (float, int) or not math.isfinite(condition[k]) for k in ('temperatureC', 'vddV', 'vssV')) or condition['vssV'] != 0 or condition['vddV'] <= 0:
        raise ValueError('unsupported official voltage reference')
    refs = [r['selectedLiberty'], e['sourceLiberty'], pdk['inventory']]
    raw = [read(ref) for ref in refs]
    if raw[0] != raw[1]:
        raise ValueError('selected official Liberty source bytes differ')
    libraries = lib_groups(raw[0].decode('utf8'), 'library')
    if len(libraries) != 1:
        raise ValueError('one complete official Liberty library required')
    body = next(iter(libraries.values()))
    unit = re.fullmatch(r'([0-9]+(?:\.[0-9]+)?)\s*(V|mV|uV)', attr(body, 'voltage_unit'))
    if not unit or Decimal(unit[1]) <= 0:
        raise ValueError('unsupported official voltage unit')
    scale = {'V': Decimal(1), 'mV': Decimal('0.001'), 'uV': Decimal('0.000001')}[unit[2]] * Decimal(unit[1])
    voltage, temperature = Decimal(attr(body, 'nom_voltage')), Decimal(attr(body, 'nom_temperature'))
    if not voltage.is_finite() or not temperature.is_finite() or voltage * scale != Decimal(str(condition['vddV'])) or temperature != Decimal(str(condition['temperatureC'])):
        raise ValueError('actual official Liberty nominal condition differs')
    masters = sorted(lib_groups(raw[0].decode('utf8'), 'cell'))
    if not masters:
        raise ValueError('official Liberty has no cells')
    for ref, before in zip(refs, raw):
        if read(ref) != before:
            raise ValueError('official provenance changed')
    return {'schemaVersion': 'acg.official-library-source-proof.v1',
            'basis': 'official-library-provenance', 'measurementPerformed': False,
            'branch': 'reference', 'selectedLiberty': r['selectedLiberty'],
            'sourceLiberty': e['sourceLiberty'], 'pdk': pdk, 'condition': condition,
            'masters': masters, 'eligibleForFlow': False,
            'scope': 'Administrator-pinned official source and actual nominal conditions only; no new dual measurement, PV, SITE/PDN or upstream-signature claim'}
