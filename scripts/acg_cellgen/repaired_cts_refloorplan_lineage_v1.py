"""Authenticate paired regenerated-floorplan placement for fresh CTS only."""
import copy
import repaired_area_placement_v2 as placement
from repaired_cts_lineage_v1 import canonical

def render_reservation(current,original,expected_name):
    current=copy.deepcopy(current)
    dbu=original.get('dbu')
    if type(dbu) is not int or dbu<=0:raise ValueError('authenticated prior master DBU missing')
    current['dbu']=dbu
    if current.get('plan') is not None:
        master=original.get('actualTapMaster')
        if not isinstance(master,dict):raise ValueError('authenticated prior tap master missing')
        placement.tap_inventory_spec(current,master,dbu,expected_name)
        current['actualTapMaster']=master
    return current

def verify(request_ref,receipt_ref):
    effective,actual=placement.verify(request_ref,receipt_ref)
    result={}
    effective=copy.deepcopy(effective)
    placement_request=placement.read(request_ref)
    floor_request=placement.read(placement_request['floorplanRequest'])
    for branch in ('reference','treatment'):
        item=actual[branch]
        if item.get('legalPlacement') is not True or item.get('electricalObservation')!='UNAVAILABLE_UNTIL_FRESH_CTS_CASE_ACTIVITY_RESTORE':
            raise ValueError('authenticated legal structural placement required')
        original=placement.read(floor_request['branches'][branch]['reservation'])
        current=placement.read(item['reservation'])
        rendered=render_reservation(current,original,floor_request['branches'][branch]['tapMaster'])
        effective['branches'][branch]['reservation']=item['reservation']
        effective['branches'][branch]['renderReservation']=rendered
        after=placement.read(item['after'])
        result[branch]=dict(checkpoint=item['checkpoint'],result=placement.read(receipt_ref)['branches'][branch]['result'],library=effective['branches'][branch]['library'],reservation=item['reservation'],instances=len(after['instances']),sourceCheckpoint=item['sourceCheckpoint'])
    return dict(status='PAIRED_REPAIR_AUTHENTICATED_FOR_FRESH_CTS_ONLY',request=request_ref,receipt=receipt_ref,branches=result,activity='UNAVAILABLE_UNTIL_FRESH_CTS',eligibleForFlow=False,eligibleForPpa=False),effective
