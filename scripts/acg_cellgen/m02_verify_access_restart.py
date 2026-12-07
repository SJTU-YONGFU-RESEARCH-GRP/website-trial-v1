"""Compare continuous and checkpoint-restored routing on the recorded small design."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from m02_sampled_alignment import checked, read, ref


def verify(evidence, check_digest=False):
    record = read(evidence)
    binary, script, writer, technology, cells, design = map(checked, record['inputs'])
    if script.with_name('m02_save_pin_access.tcl') != writer:
        raise ValueError('Checkpoint writer differs from the one sourced by the probe')
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        env = dict(os.environ, M02_TECH=str(technology), M02_CELLS=str(cells),
                   M02_DEF=str(design), M02_OUT=directory,
                   M02_PIN_ACCESS_OUTPUT=str(root/'saved.odb'))
        if check_digest:
            writer_line = '  source [file join [file dirname [info script]] m02_save_pin_access.tcl]'
            original = script.read_text()
            if original.count(writer_line) != 1:
                raise ValueError('Cannot locate the recorded checkpoint writer')
            env['M02_WRITER'] = str(writer)
            env['M02_DIGEST_HOOK'] = str(writer.with_name('m02_pin_access_digest.tcl'))
            script = root/'probe-with-digest.tcl'
            script.write_text(original.replace(writer_line, '  source $::env(M02_WRITER)\n  source $::env(M02_DIGEST_HOOK)'))
        for mode in ('continuous', 'restored'):
            run = subprocess.run([binary, '-threads', str(record['threads']), '-exit', script],
                           env=dict(env, M02_MODE=mode), timeout=60, check=True,
                           stdout=subprocess.PIPE if check_digest else None, text=True)
            if check_digest and mode=='continuous':
                output = Path(env['M02_PIN_ACCESS_OUTPUT'])
                lines = run.stdout.splitlines()
                saved, hashed = 'M02_PIN_ACCESS_SAVED '+str(output), 'M02_PIN_ACCESS_SHA256 '+ref(output)['sha256']
                if lines.count(saved)!=1 or lines.count(hashed)!=1 or lines.index(saved)>=lines.index(hashed):
                    raise ValueError('Native checkpoint digest missing, out of order or incorrect')
                print(hashed)
        for extension in ('points', 'guide', 'def', 'drc'):
            first = root/('continuous.' + extension)
            second = root/('restored.' + extension)
            expected = record['equalAcrossProcesses'][extension]
            if (first.read_bytes() != second.read_bytes() or
                    first.stat().st_size != expected['bytes'] or
                    ref(first)['sha256'] != expected['sha256']):
                raise ValueError('Continuous and restored runs must reproduce recorded ' + extension)
        print('Verified access points, global guides, routed DEF and DRC report.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('evidence', type=Path)
    parser.add_argument('--check-digest', action='store_true', help='Verify the fixed-route digest hook on a real saved OpenROAD database')
    args = parser.parse_args()
    verify(args.evidence, args.check_digest)
