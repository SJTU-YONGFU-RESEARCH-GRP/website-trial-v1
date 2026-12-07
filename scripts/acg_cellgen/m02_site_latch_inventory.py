"""Inspect site latch roles and, with a current CTS receipt, locate both physical latches."""
import argparse
import importlib
import importlib.util
import json
import sys
from pathlib import Path

from m02_prepare_site_ff_observer import checked, reference

DOMAIN_SHA = 'e458cd230736faf3757e0e42192db8ee149fa28248ac62d794a654f8a1bb0aac'


def inventory(site_ref, observer, latch_source, stage_ref=None, receipt_ref=None):
    site = json.loads(checked(site_ref).read_bytes())
    recipe = json.loads(checked(site['recipe']).read_bytes())
    package = importlib.import_module('domain_producer')
    binding = json.loads(checked(package.BINDING).read_bytes())
    if Path(package.__file__).resolve().parent != observer or binding['schemaVersion'] != 'acg.ff.site-observer-source-binding.v1':
        raise ValueError('Unexpected site observer')
    if any(r not in binding['closure'] for r in [site['config'], site['recipe'], *recipe['helperClosure']]):
        raise ValueError('Site recipe differs from observer binding')
    source = checked({'path': str(latch_source), 'sha256': DOMAIN_SHA})
    spec = importlib.util.spec_from_file_location('site_latch_domain', source)
    domain = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(domain)
    if (stage_ref is None) != (receipt_ref is None):
        raise ValueError('Both stage input and CTS receipt required')
    with package.runtime_context() as fresh:
        pair = None
        if stage_ref is not None:
            stage = json.loads(checked(stage_ref).read_bytes())
            if stage['stage'] != 'cts' or stage['recipe'] != site['recipe']:
                raise ValueError('Expected CTS stage from the bound recipe')
            if site.get('run') is not None:
                if binding.get('run') != site['run']:
                    raise ValueError('Inventory and observer runs differ')
                package.require_site_stage(stage_ref)
            pair = fresh.verify(stage_ref, receipt_ref)
            if pair['status'] != 'AUTHENTICATED_FRESH_STRUCTURAL_CTS_PAIR':
                raise ValueError('Current paired CTS result required')
        result = {}
        for branch in ('reference', 'treatment'):
            library = recipe['branches'][branch]['liberty']
            text = checked(library).read_text()
            if pair is None:
                supported, unsupported = domain.roles(text, fresh.lib_groups, fresh.attributes)
                result[branch] = dict(library=library, supported=supported, unsupported=sorted(unsupported))
                continue
            if pair['effective']['branches'][branch]['library'] != library:
                raise ValueError('Actual CTS library differs from site recipe')
            request = fresh.read(pair['request'])
            mapped = request['branches'][branch]['mappedJson']
            module = fresh.read(mapped)['modules'][pair['common']['top']]
            expected, catalog = domain.discover(text, module, fresh.lib_groups, fresh.attributes)
            snapshot = pair['branches'][branch]['after']
            endpoint = domain.from_snapshot(fresh.read(snapshot), expected, catalog)
            result[branch] = dict(library=library, mapped=mapped, snapshot=snapshot, endpoint=endpoint)
        if pair is not None and fresh.verify(stage_ref, receipt_ref) != pair:
            raise ValueError('CTS evidence changed during inventory')
        checked(site_ref)
        return dict(scope='cts-endpoints' if pair else 'library-roles', recipe=site['recipe'],
                    ctsReceipt=receipt_ref, stageInput=stage_ref, branches=result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('site', 'observer', 'latch_source'):
        parser.add_argument(key, type=Path)
    parser.add_argument('--stage', type=Path)
    parser.add_argument('--receipt', type=Path)
    args = parser.parse_args()
    observer = args.observer.resolve()
    sys.path.insert(0, str(observer))
    result = inventory(reference(args.site.resolve()), observer, args.latch_source.resolve(),
                       reference(args.stage.resolve()) if args.stage else None,
                       reference(args.receipt.resolve()) if args.receipt else None)
    print(json.dumps(result, indent=2))
