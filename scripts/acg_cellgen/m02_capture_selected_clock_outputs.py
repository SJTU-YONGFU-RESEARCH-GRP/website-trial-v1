"""Acquire or replay both clock output fixtures for either or both DFFs in a delivered Web library."""
import argparse
import fcntl
from pathlib import Path

from m02_7t_dff_catalog import load, read, ref, save
from m02_dff_paired_clock_baseline import measure_cell
from m02_ibex_finish_from_floorplan import checked
from m02_web_candidate_from_release import clock_output_views


def previous_capture(previous, request, qualification, role, index):
    source = read(previous)
    original = load(source['delivery'])
    web = load(source['qualification'])
    release = load(web['releaseReadback'])
    template = release['cells'][request['master']]['template']
    if (original['qualification'] != source['qualification'] or original['candidate'] != web['candidate']
            or source['template'] != template or source['selectedLiberty'] != release['liberty']
            or source['role'] != role or web['coordinate'] != qualification['coordinate']):
        raise ValueError('Archived capture belongs to another cell or process coordinate')
    parent = load(template)
    for field in ('master','function','pins','asyncControl','conditions','modelEntry','models','modelSection',
                  'netlist','extractedNetlist','extractionEvidence','gds','timingEvidence','ngspice','spinit',
                  'extractedDataEvidence'):
        if request[field] != parent[field]:
            raise ValueError('Archived clock input differs: '+field)
    capture = source['evidence']
    record = load(capture)
    if (record['dataIndex'] != ref(index) or record['request'] != request['extractedDataEvidence']['baseRequest']
            or record['cell'] != role):
        raise ValueError('Archived clock capture uses another data constraint measurement')
    return capture


def ibex_readback(web, binding, request, result, widths_file, output):
    from m02_check_dff_clock_output import sta_clock_readback
    widths = read(widths_file)
    inputs = load(widths['inputs'])
    library = checked(widths['liberty'])
    settings = ('LIB_FILES','BC_LIB_FILES','WC_LIB_FILES','TC_LIB_FILES')
    if (widths['candidate'] != web['candidate'] or widths['qualification'] != binding['qualification']
            or inputs['receipt'] != web['library'] or inputs['views']['liberty'] != widths['liberty']
            or any(inputs['resolved'][key] != [str(library)] for key in settings)):
        raise ValueError('Ibex input belongs to a different Web selection')
    published = result['selectedReadback']['picoseconds']
    expected = {edge:dict(measuredDelayPs=row['delayPs'], measuredSlewPs=row['slewPs'])
                for edge,row in published.items()}
    actual = sta_clock_readback(request,library,expected,output/'ibex-sta')
    if actual['picoseconds'] != published:
        raise ValueError('Ibex time or slew differs from Web selection')
    return dict(widths=ref(widths_file),inputs=widths['inputs'],liberty=widths['liberty'],readback=actual)


def acquire(delivery_file, role, output, previous_file=None, widths_file=None):
    delivery = read(delivery_file)
    qualification = load(delivery['qualification'])
    inputs = load(delivery['inputs'])
    release = load(qualification['releaseReadback'])
    selected = checked(release['liberty'])
    if (qualification['candidate'] != delivery['candidate'] or inputs['coordinate'] != qualification['coordinate']
            or release['liberty'] != load(qualification['plan'])['branches']['treatment']['liberty']):
        raise ValueError('Web plan does not match delivered clock selection')
    cell, = [cell for cell in release['cells'].values()
             if load(cell['template'])['function'] == 'DFF_' + role.upper()]
    request = load(cell['template'])
    binding = dict(delivery=ref(delivery_file), qualification=delivery['qualification'], role=role,
                   template=cell['template'], selectedLiberty=release['liberty'])
    if previous_file is not None:
        if 'pairedClockEvidence' in request:
            raise ValueError('Selected template already supplies a paired capture')
        evidence = previous_capture(previous_file,request,qualification,role,checked(inputs['dataIndex']))
        binding['replayedVerification'] = ref(previous_file)
    marker = output/'clock-selection.json'
    if marker.exists() and read(marker) != binding:
        raise ValueError('Output directory already belongs to a different clock selection')
    previous = output/'verification.json'
    if previous.exists() and any(read(previous)[k] != binding[k] for k in ('delivery','qualification','template','selectedLiberty')):
        raise ValueError('Stored verification belongs to a different clock selection')
    save(marker, binding)
    if 'pairedClockEvidence' in request:
        result = clock_output_views(cell['template'], selected, output/'views')
    else:
        index = checked(inputs['dataIndex'])
        inventory = read(index)
        data = request['extractedDataEvidence']
        if (request['extractedClockEvidence'] != data or data['baseRequest'] != inventory['cells'][role]['request']
                or any(inventory['arcs'][role+'-'+arc]['result'] != value for arc,value in data['arcs'].items())):
            raise ValueError('Input index and selected data characterization differ')
        if previous_file is None:
            capture = output/(role+'-capture')
            report = measure_cell(index, role, capture)
            if not report['stable']:
                raise ValueError('Direct and independent clock samples exceed the stability limit')
            evidence = ref(capture/'paired-clock.json')
        result = clock_output_views(cell['template'], selected, output/'views', captured=evidence,
                                    published_ps=cell['clockReadback']['picoseconds'])
    published = result['selectedReadback']['picoseconds']
    differences = {}
    for side, view in result['clockOnlyViews'].items():
        measured = view['readback']['picoseconds']
        differences[side] = {
            edge: {metric: measured[edge][metric] - value for metric, value in row.items()}
            for edge, row in published.items()
        }
    report = {**binding, **result, 'measuredMinusPublishedPs': differences}
    if widths_file is not None:
        backend = ibex_readback(qualification,binding,request,result,widths_file,output)
    save(output/'verification.json', report)
    if widths_file is not None:
        save(output/'ibex-readback.json', dict(verification=ref(output/'verification.json'), **backend))


def collect_role(delivery, role, output, previous, widths, with_power):
    output.mkdir(parents=True, exist_ok=True)
    with (output/'acquisition.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        acquire(delivery, role, output, previous, widths)
        capture = ref(output/'verification.json')
        result = dict(clock=capture)
        if widths:
            result['ibex'] = ref(output/'ibex-readback.json')
        if with_power:
            from m02_joint_dff_clock_power import build
            build(read(delivery)['qualification'],capture,output/'joint-clock-power')
            result['joint'] = ref(output/'joint-clock-power/verification.json')
        return result


def collect_pair(delivery, output, previous, widths, with_power):
    """Collect both cells, optionally replaying the waveforms of a delivered pair."""
    output.mkdir(parents=True, exist_ok=True)
    with (output/'pair-acquisition.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        sources = dict(reset=None, set=None)
        source_pair = None
        if previous:
            if previous.resolve() == (output/'clock-output-pair.json').resolve():
                raise ValueError('Replay output would replace the source pair')
            source_pair = ref(previous)
            prior = load(source_pair)
            parent = load(prior['delivery'])
            if set(prior['cells']) != set(sources):
                raise ValueError('Archived pair requires reset and set')
            target = load(read(delivery)['qualification'])
            selected = load(target['releaseReadback'])['cells']
            index = checked(load(read(delivery)['inputs'])['dataIndex'])
            for role in sources:
                clock = checked(prior['cells'][role]['clock'])
                source = read(clock)
                if (source['role'] != role or source['delivery'] != prior['delivery']
                        or source['qualification'] != parent['qualification']):
                    raise ValueError('Archived clock cell differs from its pair')
                cell, = [c for c in selected.values() if load(c['template'])['function'] == 'DFF_'+role.upper()]
                request = load(cell['template'])
                evidence = previous_capture(clock,request,target,role,index)
                if 'pairedClockEvidence' in request:
                    if request['pairedClockEvidence'] != evidence:
                        raise ValueError('Registered clock waveform differs from the supplied pair')
                else:
                    sources[role] = clock
        cells = {role: collect_role(delivery,role,output/('delivery-'+role),source,widths,with_power)
                 for role, source in sources.items()}
        report = dict(delivery=ref(delivery),cells=cells)
        if source_pair:
            checked(source_pair)
            report['replayedFrom'] = source_pair
        save(output/'clock-output-pair.json',report)
        return ref(output/'clock-output-pair.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('delivery', type=Path)
    parser.add_argument('role', choices=['reset','set','both'])
    parser.add_argument('output', type=Path)
    parser.add_argument('--replay-from', type=Path, help='Replay a compatible single-cell verification or a clock-output-pair.json for both')
    parser.add_argument('--ibex-widths',type=Path,help='Check propagation timing in the effective library from this Ibex preparation')
    parser.add_argument('--with-power-views',action='store_true',help='Read timing and power together from both measured DFF views')
    args = parser.parse_args()
    delivery = args.delivery.resolve()
    output = args.output.resolve()
    widths = args.ibex_widths.resolve() if args.ibex_widths else None
    previous = args.replay_from.resolve() if args.replay_from else None
    if args.role == 'both':
        collect_pair(delivery,output,previous,widths,args.with_power_views)
    else:
        collect_role(delivery,args.role,output,previous,widths,args.with_power_views)
