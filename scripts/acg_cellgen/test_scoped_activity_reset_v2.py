"""Host Tcl fixtures test control semantics; they are not native STA evidence."""
import subprocess
import pytest
import scoped_activity_reset_v2 as reset
import scoped_async_operation_v1 as original
import scoped_async_runtime_v1 as runtime


def run_tcl(script):
    result = subprocess.run(['tclsh'],input=script,text=True,capture_output=True,timeout=5)
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_exact_reversal_preserves_all_other_bytes():
    for script in (original.render_tcl([], 'scope-test'), runtime.hook(dict(
        catalog={'buf':'combinational'},masters={},policyDigest='scope-test'))):
        optimized=reset.optimize_hook(script)
        assert optimized.replace(reset.NEW,reset.OLD)==script
        assert optimized.count(reset.NEW)==1


@pytest.mark.parametrize('script', ['',reset.OLD*2,' '+reset.OLD,
    reset.OLD.rstrip(),reset.OLD.replace('*','a*'),reset.OLD+'# acg_activity_reset_v2_pin\n',
    reset.OLD+'# sta::unset_power_pin_activity\n',None])
def test_unexpected_hook_shape_rejected(script):
    with pytest.raises(ValueError): reset.optimize_hook(script)


def test_same_multi_pin_set_order_and_unrelated_activity_preserved():
    prefix='''namespace eval sta {}
set state [dict create p0 {0.2 0.7 user} p1 {0.3 0.8 user} untouched {0.4 0.9 user}]
set calls {}
proc get_pins {args} {return {p1 p0}}
proc sta::unset_power_pin_activity {pin} {
  lappend ::calls $pin
  dict unset ::state $pin
}
proc unset_power_activity {args} {
  foreach pin [lindex $args 1] {sta::unset_power_pin_activity $pin}
}
'''
    tail='puts [list $calls $state [info exists acg_activity_reset_v2_pin]]\n'
    assert run_tcl(prefix+reset.OLD+tail)==run_tcl(prefix+reset.optimize_hook(reset.OLD)+tail)
    assert 'untouched {0.4 0.9 user}' in run_tcl(prefix+reset.NEW+tail)


def test_missing_native_api_and_existing_temporary_fail_before_query():
    for prefix in ('', 'namespace eval sta {};proc sta::unset_power_pin_activity {pin} {};set acg_activity_reset_v2_pin old\n'):
        text=run_tcl(prefix+'proc get_pins {args} {error "query must not occur"}\n'+
            'set code [catch {\n'+reset.NEW+'} message]\nputs "$code:$message"\n')
        assert text.startswith('1:') and 'query must not occur' not in text


def test_empty_pin_set_matches_public_reset():
    text=run_tcl('namespace eval sta {};proc sta::unset_power_pin_activity {p} {error unexpected}\n'+
      'proc get_pins {args} {return {}}\n'+reset.NEW+'puts [info exists acg_activity_reset_v2_pin]\n')
    assert text.strip()=='0'
