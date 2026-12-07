"""Read routing-marker demand and CTS clock rules from a failed global-route checkpoint."""
import argparse
from collections import Counter
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from m02_ibex_finish_from_floorplan import checked, read, ref, save


def summarize(receipt, binary):
    source = read(receipt)
    failure = read(checked(source['failure']))
    if failure['stage'] != 'grt' or source['log'] != failure['log']:
        raise ValueError('Expected the failed global-routing log and its input checkpoint')
    checked(source['log'])
    checkpoint = read(checked(failure['inputCheckpoint']))
    database = checked(checkpoint['output'])
    with TemporaryDirectory() as scratch:
        folder = Path(scratch)
        script = folder/'read.tcl'
        script.write_text("""read_db $::env(M02_CTS)
set out [open $::env(M02_NETS) w]
foreach net [[ord::get_db_block] getNets] {
    set rule [$net getNonDefaultRule]
    set name ""
    if {$rule ne "NULL"} {set name [$rule getName]}
    puts $out [join [list [$net getName] [$net getSigType] $name] "\\t"]
}
close $out
""")
        table = folder/'nets.tsv'
        subprocess.run([binary,'-no_init','-exit',script],check=True,stdout=subprocess.DEVNULL,
                       env=dict(os.environ,M02_CTS=str(database),M02_NETS=str(table)))
        nets = {}
        for line in table.read_text().splitlines():
            name, kind, rule = line.split('\t')
            nets[name] = (kind, rule)
    reports = []
    for row in source['reports']:
        lines = checked(row['report']).read_text().splitlines()
        if len(lines)%4:
            raise ValueError('Incomplete native marker')
        groups = {}
        for i in range(0,len(lines),4):
            match = re.fullmatch(r'\s*comment: capacity:(\d+) usage:(\d+) congestion:(\d+)',lines[i+2])
            fields = lines[i+1].split()
            if not match or fields[:1]!=['srcs:'] or any(not s.startswith('net:') for s in fields[1:]):
                raise ValueError('Unexpected native congestion record')
            capacity, usage, excess = map(int,match.groups())
            if usage-capacity!=excess or excess<=0:
                raise ValueError('Inconsistent overflow')
            names = {s[4:] for s in fields[1:]}
            clocks = {n for n in names if n in nets and nets[n][0]=='CLOCK' and nets[n][1]}
            key = ('clockWithRule' if clocks else 'noIdentifiedClockWithRule',
                   'usageMatchesSourceCount' if usage==len(names) else 'usageDiffersFromSourceCount')
            stats = groups.setdefault(key,Counter())
            stats.update(markers=1,overflow=excess,usage=usage,listedSources=len(names),
                         sourcesAbsentFromCheckpoint=sum(n not in nets for n in names))
        reports.append(dict(report=row['report'],groups=[dict(clockClass=k[0],usageClass=k[1],**v)
                                                         for k,v in sorted(groups.items())]))
    return dict(receipt=ref(receipt),database=ref(database),openroad=ref(binary),reports=reports)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('receipt',type=Path)
    parser.add_argument('openroad',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    save(args.output,summarize(args.receipt.resolve(),args.openroad.resolve()))
