import copy
import pytest
from physical_route_runner_v6 import check_branch_inputs

def fixture():
 p={'library':{'path':'/research.lib','sha256':'x'},'additionalLefs':[{'path':'/buf.lef','sha256':'y'}],'lefs':[{'path':'/inv.lef','sha256':'z'}],'roles':{'cts_buffer':['research_buf','Y']}}
 q={'liberty':p['library'],'additionalLefs':p['additionalLefs'],'selectedBuffer':'research_buf'}
 return q,{'LIB_FILES':'/research.lib','SC_LEF':'/inv.lef'},p

def test_authenticated_branch_exact():
 q,e,p=fixture();check_branch_inputs(q,e,p)

@pytest.mark.parametrize('field',['liberty','additionalLefs','selectedBuffer','LIB_FILES','SC_LEF'])
def test_reject_changed_branch_inputs(field):
 q,e,p=fixture();q=copy.deepcopy(q);e=copy.deepcopy(e)
 if field in e:e[field]='/wrong'
 elif field=='liberty':q[field]={'path':'/wrong','sha256':'x'}
 elif field=='additionalLefs':q[field]=[]
 else:q[field]='wrong'
 with pytest.raises(ValueError,match='authenticated replay'):check_branch_inputs(q,e,p)
