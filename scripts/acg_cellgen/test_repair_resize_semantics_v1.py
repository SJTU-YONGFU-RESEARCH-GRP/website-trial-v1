import unittest

class Raises:
    def __init__(self, exception): self.ctx=unittest.TestCase().assertRaises(exception)
    def __enter__(self): return self.ctx.__enter__()
    def __exit__(self,*args): return self.ctx.__exit__(*args)

class pytest:
    raises=Raises
from repair_resize_semantics_v1 import equal_expr, check_pair

def test_truth_table_and_unknown_syntax():
    assert equal_expr('A & !SLEEP', '!SLEEP * A', {'A','SLEEP'})
    assert not equal_expr('A & !SLEEP', 'A | SLEEP', {'A','SLEEP'})
    with pytest.raises(ValueError): equal_expr('A ? SLEEP', 'A', {'A','SLEEP'})
    with pytest.raises(ValueError): equal_expr('A & OTHER', 'A', {'A','SLEEP'})

def test_isolation_metadata_and_powerdown_fail_closed():
    def cell(function='A', isolation='true', power='(!VPWR+VGND)'):
        return '''is_isolation_cell : "%s";
        pg_pin (VPWR) { pg_type : primary_power; }
        pg_pin (VGND) { pg_type : primary_ground; }
        pin (A) { direction : input; isolation_cell_data_pin : true; }
        pin (X) { direction : output; function : "%s"; power_down_function : "%s"; }
        ''' % (isolation,function,power)
    lef='''PIN A\n DIRECTION INPUT ;\n USE SIGNAL ;\nEND A\nPIN X\n DIRECTION OUTPUT ;\n USE SIGNAL ;\nEND X\nPIN VPWR\n DIRECTION INOUT ;\n USE POWER ;\nEND VPWR\nPIN VGND\n DIRECTION INOUT ;\n USE GROUND ;\nEND VGND\n'''
    macros={'old':lef,'new':lef}
    assert check_pair('old','new',{'old':cell(),'new':cell()},macros)['status']=='PRELIMINARY_ONLY_NOT_AUTHORITY'
    with pytest.raises(ValueError): check_pair('old','new',{'old':cell().replace('primary_power','mystery'),'new':cell().replace('primary_power','mystery')},macros)
    with pytest.raises(ValueError): check_pair('old','new',{'old':cell(),'new':cell(isolation='false')},macros)
    with pytest.raises(ValueError): check_pair('old','new',{'old':cell(),'new':cell(function='!A')},macros)
    with pytest.raises(ValueError): check_pair('old','new',{'old':cell(),'new':cell(power='VPWR')},macros)
    with pytest.raises(ValueError): check_pair('old','new',{'old':cell(),'new':cell()+'\nff (IQ, IQN) { next_state : A; }'},macros)
    with pytest.raises(ValueError): check_pair('old','new',{'old':cell(),'new':cell().replace('pin (A)', 'pin (B)')},macros)
    with pytest.raises(ValueError): check_pair('old','new',{'old':cell(),'new':cell()+' mystery (x) { bogus : 1; }'},macros)
    assert check_pair('old','new',{'old':cell(),'new':cell().replace('\n        pin (A)', ' pin (A)')},macros)['status']=='PRELIMINARY_ONLY_NOT_AUTHORITY'
    with pytest.raises(ValueError): check_pair('old','new',{'old':cell(),'new':cell().replace('function : \"A\";', '/* function : \"A\"; */')},macros)

if __name__ == "__main__":
    test_truth_table_and_unknown_syntax()
    test_isolation_metadata_and_powerdown_fail_closed()
    print("2 tests passed")

def test_graph_area_and_rejections():
    import copy
    from repair_resize_semantics_v1 import audit_repair
    cell='''
    pg_pin (VPWR) { pg_type : primary_power; }
    pg_pin (VGND) { pg_type : primary_ground; }
    pin (A) { direction : input; }
    pin (X) { direction : output; function : "A"; }
    '''
    lef='''SIZE 1 BY 2 ;
PIN A
 DIRECTION INPUT ;
 USE SIGNAL ;
END A
PIN X
 DIRECTION OUTPUT ;
 USE SIGNAL ;
END X
PIN VPWR
 DIRECTION INOUT ;
 USE POWER ;
END VPWR
PIN VGND
 DIRECTION INOUT ;
 USE GROUND ;
END VGND
'''
    cells={k:cell for k in ('old','new','buf')}; macros={k:lef for k in cells}
    inst=lambda master:dict(master=master,fixed=False,pg={'VPWR':{'type':'POWER','net':'VDD'},'VGND':{'type':'GROUND','net':'VSS'}})
    term=lambda net,direction:dict(net=net,direction=direction,type='SIGNAL')
    before=dict(instances={'u':inst('old')},terminals={'B:in':term('n','INPUT'),'I:u/A':term('n','INPUT'),'I:u/X':term('out','OUTPUT'),'B:out':term('out','OUTPUT')})
    after=copy.deepcopy(before);after['instances']['u']['master']='new';after['instances']['b']=inst('buf')
    after['terminals']['I:u/A']['net']='n2';after['terminals']['I:b/A']=term('n','INPUT');after['terminals']['I:b/X']=term('n2','OUTPUT')
    result=audit_repair(before,after,cells,macros,set(cells),{'POWER':'VDD','GROUND':'VSS'})
    assert result['resizeCount']==1 and result['insertedCount']==1 and result['originalEndpointPartitionsPreserved']
    for mutate in ('floating','cycle','multidriver','pg','badmaster','wrongrail','crossrail'):
        bad=copy.deepcopy(after)
        if mutate=='floating': bad['terminals']['I:b/A']['net']=None
        if mutate=='cycle': bad['terminals']['I:b/X']['net']='n'
        if mutate=='multidriver': bad['terminals']['I:u/X']['net']='n2'
        if mutate=='pg': bad['instances']['u']['pg']['VPWR']['net']='other'
        if mutate=='badmaster': bad['instances']['b']['master']='bad'
        if mutate=='wrongrail': bad['instances']['b']['pg']['VPWR']['net']='OTHER'
        if mutate=='crossrail': bad['instances']['b']['pg']['VPWR']['net']='VSS'
        with pytest.raises(ValueError): audit_repair(before,bad,cells,macros,set(cells),{'POWER':'VDD','GROUND':'VSS'})

def test_unknown_groups_and_conditions_rejected():
    from repair_resize_semantics_v1 import conditional_signatures
    a='''timing () {
 related_pin : "A";
 when : "SLEEP";
}'''
    b=a.replace('"SLEEP"','"!SLEEP"')
    assert conditional_signatures('/* '+a+' */') == []
    assert conditional_signatures(a)!=conditional_signatures(b)
    assert conditional_signatures(a)!=conditional_signatures(a+'\n'+a)
    with pytest.raises(ValueError): conditional_signatures(a.replace('related_pin', 'mystery_semantics'))
    with pytest.raises(ValueError): conditional_signatures(a.replace('SLEEP','A ? B'), allowed={'A','B'})
    with pytest.raises(ValueError): conditional_signatures(a.replace('SLEEP','UNKNOWN'), allowed={'A','B'})
    from repair_resize_semantics_v1 import validate_liberty_structure
    validate_liberty_structure('pin (A) { direction : input; timing () { related_pin : A; } }')
    for bad in ('pin (A) { direction : input; mystery (X) { x : 1; } }', 'pin (A) { direction : input; unknown_call (x); }', 'pin (A) { direction : input; timing (extra) { related_pin : A; } }', 'pin (A) { direction : input; timing () { x : 1; }'):
        with pytest.raises(ValueError): validate_liberty_structure(bad)

if __name__ == '__main__':
    test_graph_area_and_rejections()
    test_unknown_groups_and_conditions_rejected()
    print('2 additional tests passed')

def test_library_cell_scope_and_quoted_spoof():
    from repair_resize_semantics_v1 import library_cells
    text='library(x) { note : "\n cell(fake) { pin(A) { direction : input; } }\n"; cell(real) { pin(A) { direction : input; } } }'
    assert set(library_cells(text)) == {'real'}
    for bad in ('library(x) { cell(a) {} cell(a) {} }',
                'library(x) { wrapper(y) { cell(a) {} } }',
                'library(x) { cell(a) {}', 'library(x) {} library(y) {}',
                'library(x) { note : "unterminated', 'library(x) { /* unterminated',
                'library(x) { // cell(fake)\n { pin(A) { direction : input; } } }',
                'library(x) { bogus : cell(fake) { pin(A) { direction : input; } } }',
                'library(x) { bogus : value }', 'library(x) {} garbage'):
        with pytest.raises(ValueError): library_cells(bad)
