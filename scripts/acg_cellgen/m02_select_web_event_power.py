"""Publish both measured DFF power tables, assemble the selected web library and check Ibex."""
import argparse
from pathlib import Path

from m02_7t_dff_catalog import load, read, ref
from m02_advance_dff_candidate import advance
from m02_ibex_finish_from_floorplan import checked, save
from m02_publish_dff_release import publish
from m02_candidate_clock_widths import prepare_ibex


def select(previous, output, fixtures, clock_pair=None):
    delivery=read(previous/'delivery.json')
    inputs=load(delivery['inputs'])
    catalog=checked(inputs['catalog']).parent
    entries=read(catalog/'experimental-catalog.json')['cells']
    publications={}
    output.mkdir(parents=True,exist_ok=True)
    for master,row in inputs['pair'].items():
        request=load(row['template'])
        role={'DFF_RESET':'reset','DFF_SET':'set'}[request['function']]
        scale=request['sourceProvenance']['thresholdVariant']['scale']
        entry,=[e for e in entries if e['master']==master and e['function']==request['function']]
        if load(entry['config'])['charRuntime']['coordinateTemplates'][scale]!=row['template']:
            raise ValueError('Different selected parent DFF')
        work=output/(role+'-release')
        publish(request,catalog,entry,work,'m02_dff_selected_event_producer.py')
        publications[role]=work
    candidate=output/'candidate'
    result=advance(previous,publications['reset'],candidate,fixtures,second=publications['set'])
    receipt = verify_backend(previous, output, result, clock_pair)
    from m02_submit_library_coordinates import COORDINATES
    if output.name in COORDINATES and all((output.parent/key/'selected-power-delivery.json').is_file()
                                          for key in COORDINATES):
        from m02_verify_selected_library_family import verify_family
        verify_family(output.parent)
    return receipt


def previous_clock_pair(previous):
    """Reuse the measured pair registered for this exact parent delivery."""
    delivery = previous/'delivery.json'
    library = Path(load(read(delivery)['inputs'])['library'])
    directory = previous/'ibex-preparation'
    directories = dict.fromkeys((directory, library.parent/'ibex-preparation'))
    markers = [path for folder in directories
               for path in (folder/'clock-pair-replay.json', *folder.glob('retry-*/clock-pair-replay.json'))
               if path.is_file() and read(path)['delivery'] == ref(delivery)]
    if not markers:
        return None
    pairs = []
    for path in markers:
        entry = read(path)
        pair = load(entry['pair'])
        widths = load(entry['widths'])
        if (entry['delivery'] != ref(previous/'delivery.json') or pair['delivery'] != entry['delivery']
                or pair['replayedFrom'] != entry['source'] or checked(widths['inputs']).parent != path.parent):
            raise ValueError('Registered clock pair belongs to another parent preparation')
        pairs.append(checked(entry['pair']))
    if len(pairs) != 1:
        raise ValueError('Multiple registered parent clock pairs: specify --clock-pair')
    return pairs[0]


def verify_backend(previous, output, result, clock_pair=None):
    candidate = output/'candidate'
    inputs = load(read(previous/'delivery.json')['inputs'])
    qualification=load(result)['qualification']
    web=load(qualification)
    measured=load(web['releaseReadback'])['cells']
    for master in inputs['pair']:
        if load(measured[master]['template'])!=load(inputs['pair'][master]['template']):
            raise ValueError('Web release changed physical measurement inputs')
    clock_pair = clock_pair or previous_clock_pair(previous)
    backend=prepare_ibex(candidate,candidate/'ibex-preparation',clock_pair)
    coverage=checked(backend).parent/'selected-backend-event-coverage.json'
    audit=read(coverage)
    if (audit['candidate']!=web['candidate'] or set(audit['cells'])!=set(inputs['pair'])
            or any(row[k]['matched']!=36 for row in audit['cells'].values() for k in ('selected','effective'))
            or any(len(row.get('selectedOpensta', [])) != 10 for row in audit['cells'].values())):
        raise ValueError('Web and Ibex must both select all measured event energies')
    record = dict(previous=ref(previous/'delivery.json'), delivery=result,
                  qualification=qualification, backend=backend, eventCoverage=ref(coverage))
    if clock_pair:
        marker = coverage.parent/'clock-pair-replay.json'
        pair = read(marker)
        if pair['delivery'] != result or pair['source'] != ref(clock_pair) or pair['widths'] != backend:
            raise ValueError('Registered clock evidence differs from this backend delivery')
        record['clockReplay'] = ref(marker)
    save(output/'selected-power-delivery.json',record)
    return record


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('previous','output','fixtures'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--clock-pair',type=Path,help='Replay an archived reset/set clock measurement for this coordinate')
    args=parser.parse_args()
    select(args.previous.resolve(),args.output.resolve(),args.fixtures.resolve(),
           args.clock_pair.resolve() if args.clock_pair else None)
