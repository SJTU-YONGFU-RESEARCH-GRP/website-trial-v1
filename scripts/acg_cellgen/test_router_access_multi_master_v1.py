import pytest
import router_access_policy_v2 as access


def item(label):
    return {key: label + key for key in ('gds', 'profile', 'vector', 'nativeAccess')}


def test_actual_master_selects_own_evidence():
    policies = {'A': item('a'), 'B': item('b')}
    assert access.master_provenance(policies, 'A') == item('a')
    assert access.master_provenance(policies, 'B') == item('b')
    assert access.select_actual_provenance(policies, {'A', 'B'}, {'A': {'raw': 'a'}, 'B': {'raw': 'b'}}) == {'A', 'B'}


def test_reference_with_no_research_masters_is_noop():
    assert not access.select_actual_provenance({'A': item('a')}, {'official'}, {})


def test_missing_annotation_and_incomplete_evidence_fail_closed():
    with pytest.raises(access.PolicyError):
        access.select_actual_provenance({'A': item('a')}, {'A'}, {})
    with pytest.raises(access.PolicyError):
        access.master_provenance({'B': item('b')}, 'A')
    with pytest.raises(access.PolicyError):
        access.master_provenance({'A': {'gds': 'x'}}, 'A')
