import pytest
from pdn_landing_typed_pg_v3 import graph_shapes

def pin(net,typ,name,layer):
 return dict(kind='iterm',net=net,terminalNet=net,signalType=typ,terminal=name,instance='tap0',layer=layer,box=[0,0,10,10])
def test_actual_tap_well_metadata_excluded_but_metal_retained():
 xs=[pin('VSS','GROUND','VGND','pwell'),pin('VDD','POWER','VPWR','nwell'),pin('VSS','GROUND','VGND','met1'),pin('VDD','POWER','VPWR','met1')]
 out=graph_shapes({'wires':[],'seeds':[],'masterItems':xs},['VDD','VSS'])
 assert [(x['net'],x['layer']) for x in out]==[('VSS','met1'),('VDD','met1')]
@pytest.mark.parametrize('net,typ,name,layer',[('VDD','POWER','VGND','pwell'),('VSS','GROUND','VPWR','nwell'),('VDD','POWER','UNKNOWN','nwell'),('VSS','GROUND','VGND','nwell')])
def test_wrong_body_identity_rejected(net,typ,name,layer):
 xs=[pin('VSS','GROUND','VNB','pwell'),pin('VDD','POWER','VPB','nwell'),pin(net,typ,name,layer)]
 with pytest.raises(ValueError,match='unclassified body'):graph_shapes({'wires':[],'seeds':[],'masterItems':xs},['VDD','VSS'])
