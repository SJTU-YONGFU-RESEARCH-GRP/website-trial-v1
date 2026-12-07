"""Assemble a measured latch and archive both measured paths alongside its selected Liberty."""
import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import load, read, ref, save
from m02_latch_paired_liberty import compare_paths


def produce(request, output):
    if output.exists():
        raise ValueError('Latch producer output already exists')
    params = read(request)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp)/'stage'
        subprocess.run([sys.executable,str(Path(__file__).with_name('latch_producer.py')),
                        '--input',str(request),'--output',str(stage)],check=True,capture_output=True)
        manifest = read(stage/'manifest.json')
        manifest['producer'] = ref(Path(__file__))
        if load(params['capacitanceRequest']).get('powerStateReference') == 'output-pin':
            paired = stage/'paired'
            compare_paths(request,manifest['outputs']['liberty']['sha256'],paired,{})
            comparison = read(paired/'comparison.json')
            for side, view in comparison['views'].items():
                view['path'] = str(output/'paired'/(side+'.lib'))
            save(paired/'comparison.json',comparison)
            manifest['pathComparison'] = dict(comparison=ref(paired/'comparison.json'), **comparison['views'])
            manifest['pathComparison']['comparison']['path'] = str(output/'paired/comparison.json')
        for role, name in [('liberty','candidate.lib'),('result','result.json')]:
            manifest['outputs'][role]['path'] = str(output/name)
        save(stage/'manifest.json',manifest)
        stage.rename(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    produce(args.input.resolve(),args.output.resolve())
