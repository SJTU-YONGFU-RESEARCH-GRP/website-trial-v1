"""Submit all four M02 library preparations from one frozen web configuration."""
import argparse
import fcntl
import hashlib
import json
from pathlib import Path
from urllib.parse import quote

from m02_architecture_doe import platform_request

COORDINATES = ('h7-v095', 'h7-v105', 'h9-v095', 'h9-v105')


def coordinate_variables(coordinate):
    height, threshold = coordinate.split('-')
    return dict(cell_height_tracks=int(height[1:]), vth0Scale=int(threshold[1:])/100,
                pin_access_count=1, pin_offset_phase=0, tx_arrangement='fold')


def check_coordinate_readiness(platform, group, advertised, config):
    points = {row['coordinate']: row['variables'] for row in advertised}
    if len(advertised) != len(COORDINATES) or set(points) != set(COORDINATES):
        raise ValueError('Server must advertise one parameter vector for each coordinate')
    for coordinate in COORDINATES:
        if points[coordinate] != coordinate_variables(coordinate):
            raise ValueError(f'Advertised parameters differ from fixed coordinate {coordinate}')
    response = platform_request(platform, 'research-library-preflight',
                                dict(groupId=group, points=[points[c] for c in COORDINATES]), config)
    if response.get('configurationId') != config or response.get('groupId') != group:
        raise ValueError('Library preflight returned a different configuration or group')
    rows = response['points']
    if len(rows) != len(COORDINATES):
        raise ValueError('Library preflight omitted a coordinate')
    for coordinate, row in zip(COORDINATES, rows):
        if row.get('coordinate') != coordinate or row.get('variables') != points[coordinate]:
            raise ValueError('Library preflight returned a different parameter vector')
        if row.get('ready') is not True or row.get('issues') != []:
            raise ValueError(f"Library preflight failed for {coordinate}: {row.get('issues')}")

    return rows


def read_campaign_status(platform, group, journal):
    record = json.loads(journal.read_text())
    binding = record['binding']
    if binding['platform'] != platform.rstrip('/') or binding['group'] != group:
        raise ValueError('Existing campaign belongs to a different platform or group')
    return dict(binding=binding, preparations=reopen_preparations(platform, record))


def reopen_preparations(platform, record):
    binding = record['binding']
    saved = record['preparations']
    if set(saved) - set(COORDINATES):
        raise ValueError('Journal contains an unknown coordinate')
    ids = [row['id'] for row in saved.values()]
    if any(not isinstance(run, str) or not run for run in ids) or len(set(ids)) != len(ids):
        raise ValueError('Invalid or duplicated preparation ID')
    preparations = {}
    for coordinate in COORDINATES:
        if coordinate not in saved:
            preparations[coordinate] = {'journalStatus': 'not-recorded'}
            continue
        run = saved[coordinate]['id']
        view = platform_request(platform, 'research-library-preparations/'+quote(run, safe=''))
        expected = coordinate_variables(coordinate)
        if view.get('id') != run or view.get('variables') != expected:
            raise ValueError(f'Saved preparation differs from the {coordinate} result')
        if 'submissionKey' in view or 'manifestSha256' in view:
            parts = (binding['group'], coordinate, binding['recipe'], binding['catalog'])
            key = 'acg-lib-' + hashlib.sha256(chr(0).join(parts).encode()).hexdigest()[:56]
            if (view.get('submissionKey') != key
                    or view.get('manifestSha256') != saved[coordinate]['manifest']['sha256']):
                raise ValueError(f'Saved preparation identity or manifest changed for {coordinate}')
        preparations[coordinate] = view
    return preparations


def selected_configuration(platform, group):
    options = platform_request(platform, 'research-library-options')
    matches = [g for g in options['groups'] if g['id']==group]
    if not options['available'] or len(matches)!=1 or set(matches[0]['coordinates'])!=set(COORDINATES):
        raise ValueError('Selected group does not advertise all four M02 coordinates')
    recipe, catalog = (options[key]['sha256'] for key in ('recipe','catalog'))
    config = hashlib.sha256((recipe+'/'+catalog).encode()).hexdigest()
    if options.get('configurationId')!=config:
        raise ValueError('Server does not confirm the selected recipe and catalog')
    binding = dict(platform=platform.rstrip('/'), group=group, recipe=recipe, catalog=catalog)
    return binding, config, matches[0]['points'], options.get('canSubmit')


def preflight(platform, group):
    binding, config, points, can_submit = selected_configuration(platform, group)
    checked = check_coordinate_readiness(platform, group, points, config)
    return dict(binding=binding, configurationId=config, canSubmit=can_submit, points=checked)


def submit(platform, group, journal):
    journal.parent.mkdir(parents=True, exist_ok=True)
    with journal.with_suffix(journal.suffix+'.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        binding, config, points, can_submit = selected_configuration(platform, group)
        if can_submit is False:
            raise ValueError('This account cannot submit research library preparations')
        record = json.loads(journal.read_text()) if journal.exists() else dict(binding=binding, preparations={})
        if record['binding']!=binding:
            raise ValueError('Existing campaign belongs to a different configuration')
        reopened = reopen_preparations(platform, record)
        pending = []
        for coordinate in COORDINATES:
            view = reopened[coordinate]
            if 'submissionKey' in view:
                record['preparations'][coordinate]['status'] = view['status']
            else:
                # Older servers confirm identity only on an idempotent creation request.
                pending.append(coordinate)
        def persist():
            temp = journal.with_name(journal.name+'.pending')
            temp.write_text(json.dumps(record, indent=2)+'\n')
            temp.replace(journal)
        if pending:
            check_coordinate_readiness(platform, group, points, config)
        persist()
        for coordinate in pending:
            result = platform_request(platform, 'research-library-preparations',
                                      dict(groupId=group,coordinate=coordinate), config)
            run = result.get('id')
            if (result.get('coordinate')!=coordinate or result.get('groupId')!=group
                    or not isinstance(run,str) or not run):
                raise ValueError('Preparation receipt belongs to a different coordinate')
            ids = record['preparations']
            if any(other!=coordinate and row['id']==run for other,row in ids.items()):
                raise ValueError('Different coordinates returned the same preparation')
            if coordinate in ids and (ids[coordinate]['id']!=run or ids[coordinate]['manifest']!=result['manifest']):
                raise ValueError('Retry returned a different preparation or manifest')
            ids[coordinate] = dict(id=run,status=result['status'],manifest=result['manifest'])
            persist()
        return record


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('platform')
    parser.add_argument('group')
    parser.add_argument('journal', type=Path, nargs='?')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--preflight', action='store_true', help='Check four fixed coordinates and report account submission permission without creating jobs')
    mode.add_argument('--status', action='store_true', help='Read saved runs and per-cell progress without submitting work')
    args=parser.parse_args()
    if args.preflight:
        result = preflight(args.platform, args.group)
    else:
        if args.journal is None:
            parser.error('a journal path is required for submission or --status')
        operation = read_campaign_status if args.status else submit
        result = operation(args.platform, args.group, args.journal.resolve())
    print(json.dumps(result, indent=2))
