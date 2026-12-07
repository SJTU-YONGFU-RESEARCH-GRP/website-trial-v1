import copy
import pytest
import repaired_area_floorplan_v3 as m

def fixture():
    tap=dict(master='tap',bbox=[0,0,2,1],orient='R0',status='LOCKED',fixed=True,pg={'P':{'type':'POWER','net':'VDD'},'G':{'type':'GROUND','net':'VSS'}})
    cell=dict(master='ff',bbox=[2,0,12,1],orient='R0',status='PLACED',fixed=False,pg={'P':{'type':'POWER','net':'VDD'}})
    before={'instances':{'cell':cell,'acg_reserved_tap_0':tap},'terminals':{'B:q':{'net':'q'}}}
    reservation={'plan':{'insertions':[dict(name='acg_reserved_tap_0',master='tap',bbox=[0,0,2,1],pg={'P':'VDD','G':'VSS'})]}}
    return before,reservation

def test_same_rule_different_branch_areas_and_site_rounding():
    a=m.floorplan(30000,10,20,1000);b=m.floorplan(60000,10,20,1000)
    assert a['targetCoreAreaDbu2']==100000 and b['targetCoreAreaDbu2']==200000
    assert a['coreDbu']!=b['coreDbu']
    for x in (a,b):
        c=x['coreDbu'];assert (c[2]-c[0])%10==0 and (c[3]-c[1])%20==0
        assert (c[2]-c[0])*(c[3]-c[1])>=x['targetCoreAreaDbu2']
    assert m.POLICY['electricalTargets']==dict(maxTransitionNs=.5,maxCapacitancePf=.04,maxFanout=20)

@pytest.mark.parametrize('args',[(0,1,1,1),(1,0,1,1),(1,1,-1,1),(1,1,1,True),(1.2,1,1,1)])
def test_invalid_dbu_inputs(args):
    with pytest.raises(ValueError):m.floorplan(*args)

def test_only_authenticated_taps_excluded_and_recreated():
    b,r=fixture();old=m.old_tap_names(b,r);assert m.repaired_area(b,old)==10
    a=copy.deepcopy(b);a['instances']['acg_reserved_tap_0']['bbox']=[14,0,16,1]
    assert m.audit_identity(b,a,old,{'acg_reserved_tap_0'})['preservedInstances']==1

@pytest.mark.parametrize('mode',['missing','unknown','master','bbox','pg','type','unmodeled-fixed'])
def test_oldtap_exception_is_narrow(mode):
    b,r=fixture();tap=b['instances']['acg_reserved_tap_0']
    if mode=='missing':del b['instances']['acg_reserved_tap_0']
    elif mode=='unknown':b['instances']['acg_reserved_tap_1']=copy.deepcopy(tap)
    elif mode=='unmodeled-fixed':b['instances']['cell']['fixed']=True
    elif mode=='pg':tap['pg']['P']['net']='VSS'
    elif mode=='type':tap['pg']['P']['type']='GROUND'
    else:tap[mode]={'master':'other','bbox':[1,0,3,1]}[mode]
    with pytest.raises(ValueError):m.old_tap_names(b,r)

@pytest.mark.parametrize('field',['master','pg','bbox','fixed','terminals','removed','added'])
def test_non_tap_identity_is_exact(field):
    b,r=fixture();a=copy.deepcopy(b)
    if field=='terminals':a['terminals']={}
    elif field=='removed':del a['instances']['cell']
    elif field=='added':a['instances']['other']=copy.deepcopy(a['instances']['cell'])
    else:a['instances']['cell'][field]={'master':'other','pg':{},'bbox':[5,0,15,1],'fixed':True}[field]
    with pytest.raises(ValueError):m.audit_identity(b,a,{'acg_reserved_tap_0'},{'acg_reserved_tap_0'})


def grids():
    return {name+axis:[[round(v[k]*1000),10000,round(v[k+1]*1000)]]
            for name,v in m.TRACKS.items() for axis,k in [('X',0),('Y',2)]}

def test_regenerated_tracks_cover_new_die():
    g=grids();assert m.validate_track_patterns(g,[0,0,100000,100000],1000)==g

@pytest.mark.parametrize('mode',['missing','pitch','origin','coverage','fractional'])
def test_tracks_missing_wrong_or_short_fail(mode):
    g=grids()
    if mode=='missing':del g['met2X']
    elif mode=='pitch':g['met2X'][0][2]+=1
    elif mode=='origin':g['met2X'][0][0]+=1
    elif mode=='coverage':g['met2X'][0][1]=1
    else:g['met2X'][0][0]=230.5
    with pytest.raises(ValueError):m.validate_track_patterns(g,[0,0,100000,100000],1000)

def physical_ports():
    return [('q','OUTPUT','SIGNAL','q',[('PLACED',[('met2',220,0,240,100)])])]

def test_logical_ports_can_use_regenerated_coordinates():
    g=grids();p=physical_ports();assert m.validate_port_shapes(p,[0,0,1000,1000],g)['signalPorts']==1
    p[0][4][0][1][0]=('met2',680,900,700,1000)
    assert m.validate_port_shapes(p,[0,0,1000,1000],g)['signalPorts']==1

@pytest.mark.parametrize('mode',['empty','outside','offtrack','layer','unplaced','unconnected'])
def test_new_pin_geometry_must_be_real_and_on_grid(mode):
    p=physical_ports()
    if mode=='empty':p[0][4].clear()
    elif mode=='outside':p[0][4][0][1][0]=('met2',220,0,240,1100)
    elif mode=='offtrack':p[0][4][0][1][0]=('met2',221,0,241,100)
    elif mode=='layer':p[0][4][0][1][0]=('met1',220,0,240,100)
    elif mode=='unplaced':p[0][4][0]=('UNPLACED',p[0][4][0][1])
    else:p[0]=('q','OUTPUT','SIGNAL',None,p[0][4])
    with pytest.raises(ValueError):m.validate_port_shapes(p,[0,0,1000,1000],grids())


def test_geometric_target_is_not_claimed_as_r0_row_utilization():
    b,_=fixture();r=[dict(orient='R0',bbox=[0,0,20,1])]
    a=m.row_capacity(r,b)
    assert a['realizedRetainedRowOccupation']==.6
    assert a['geometricCoreUtilizationTargetPercent']==30
    assert a['legalPlacementVerified'] is False

@pytest.mark.parametrize('rows',[[],[dict(orient='MX',bbox=[0,0,20,1])],[dict(orient='R0',bbox=[0,0,5,1])]])
def test_actual_retained_rows_must_fit_all_cells_and_new_taps(rows):
    with pytest.raises(ValueError):m.row_capacity(rows,fixture()[0])


def test_old_grid_objects_must_be_destroyed_even_when_empty():
    assert m.assert_tracks_cleared({})['status']=='NO_OLD_DBTRACKGRID'
    for stale in ({'met2':{'X':[],'Y':[]}}, {'met2':{'X':[[230,10,460]],'Y':[]}}):
        with pytest.raises(ValueError):m.assert_tracks_cleared(stale)


def test_track_restore_authenticates_bytes_then_sources_bound_path(tmp_path, monkeypatch):
    import physical_bringup_prepare as auth
    import checked_tcl_eval_v1 as tcl
    from hashlib import sha256
    path=tmp_path/'tracks.tcl'
    text=''.join('make_tracks '+name+' -x_offset '+format(v[0],'.2f')+' -x_pitch '+format(v[1],'.2f')+' -y_offset '+format(v[2],'.2f')+' -y_pitch '+format(v[3],'.2f')+'\n' for name,v in m.TRACKS.items())
    path.write_text(text);reference=dict(path=str(path),sha256=sha256(path.read_bytes()).hexdigest())
    assert isinstance(auth.checked(reference),bytes)
    calls=[]
    monkeypatch.setattr(tcl,'evaluate',lambda *args:calls.append(args))
    monkeypatch.setattr(m,'track_inventory',lambda *args:{})
    monkeypatch.setattr(m,'physical_grid',lambda *args:dict(status='observed'))
    assert m.restore_tracks_and_ports(None,None,None,reference,tmp_path/'eval.json')['tracks']==reference
    assert calls[0][1]=='source {'+str(path)+'}\n'+m.PIN_COMMAND
    path.write_text(text+'#changed\n')
    with pytest.raises(ValueError):m.restore_tracks_and_ports(None,None,None,reference,tmp_path/'eval.json')
    reference['sha256']=sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError,match='track policy source differs'):m.restore_tracks_and_ports(None,None,None,reference,tmp_path/'eval.json')
    assert len(calls)==1


def test_native_trimmed_track_count_is_not_false_coverage_failure():
    assert m.expected_track_pattern(0,29960,460,920,300)==[460,32,920]
    assert m.expected_track_pattern(0,30360,460,920,300)==[460,33,920]
    assert m.expected_track_pattern(1000,30960,460,920,300)==[1460,32,920]
    assert m.expected_track_pattern(0,10000,20,1000,100)==[1020,9,1000]

def test_exact_native_counts_reject_added_or_missing_pattern():
    die=[0,0,30360,29960];widths={name:300 for name in m.TRACKS}
    g={name+axis:[m.expected_track_pattern(die[k],die[k+2],round(v[k*2]*1000),round(v[k*2+1]*1000),widths[name])]
       for name,v in m.TRACKS.items() for axis,k in [('X',0),('Y',1)]}
    m.validate_track_patterns(g,die,1000,widths)
    for delta in (-1,1):
        changed=copy.deepcopy(g);changed['met4Y'][0][1]+=delta
        with pytest.raises(ValueError):m.validate_track_patterns(changed,die,1000,widths)
