"""Replay the paired-width producer and validate every published measurement attachment."""
from pathlib import Path
from tempfile import TemporaryDirectory
from m02_7t_dff_catalog import read, ref
from dff_producer import require


def verify_outputs(request_file,folder,producer=None):
    if producer is None:
        from m02_dff_paired_width_producer import produce as producer
    with TemporaryDirectory() as temp:
        restored=Path(temp)/'producer'
        producer(request_file,restored)
        for name in ('candidate.lib','paired/direct.lib','paired/independent.lib','paired/comparison.json'):
            require((restored/name).read_bytes()==(folder/name).read_bytes(),'Different paired-width product '+name)
        for name in ('result.json','manifest.json'):
            expected=read(restored/name)
            if name=='result.json':
                expected['liberty']['path']=str(folder/'candidate.lib')
            else:
                expected['outputs']=dict(liberty=ref(folder/'candidate.lib'),result=ref(folder/'result.json'))
            require(expected==read(folder/name),'Different paired-width metadata '+name)
