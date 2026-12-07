"""Non-authorizing diagnostic event pairing; no artifact authentication.

Negative-latch transparent/opening and typed FF clock-capture pairs are supported.
Async output assertions fail closed; OpenSTA activity weighting remains approximate. Input-only table values are measured arithmetic
means after a fixed 5% spread check, not estimates or zero fallbacks.
"""
import math


def measured_load_mean(loads, samples):
    if not loads or len(loads) != len(samples) or len(set(loads)) != len(loads):
        raise ValueError('missing or duplicate load coverage')
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in samples):
        raise ValueError('missing or nonfinite measured energy')
    if any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in loads):
        raise ValueError('invalid load coverage')
    scale=max(map(abs,samples))
    if max(samples)-min(samples) > 0.05*scale:
        raise ValueError('input-only energy varies by more than 5% across loads')
    return math.fsum(samples)/len(samples)


def map_events(kind, events, *, active_level=0):
    """Return paired diagnostic groups, never synthesize an absent edge.

    FF asynchronous assertions remain unsupported; clock capture pairs are typed
    separately from no-toggle events. Polarity is explicit (default active-low).
    """
    if kind not in ('negative_latch', 'rising_reset_dff', 'rising_set_dff'):
        raise ValueError('unsupported sequential kind')
    if type(active_level) is not int or active_level not in (0, 1):
        raise ValueError('invalid asynchronous active level')
    groups={}
    seen=set()
    for ev in events:
        if ev['id'] in seen: raise ValueError('duplicate event identity')
        seen.add(ev['id'])
        role=ev['input']; before=ev['before']; after=ev['after']
        if (set(before)!=set(after) or role=='Q' or role not in before or
                any(type(v) is not int or v not in (0,1) for v in (*before.values(),*after.values())) or
                after[role] != 1-before[role] or
                any(before[k]!=after[k] for k in before if k not in (role,'Q'))):
            raise ValueError('invalid event input transition or held state')
        roles={'D','G','Q'} if kind=='negative_latch' else {'D','C','Q', 'R' if kind=='rising_reset_dff' else 'S'}
        if set(before)!=roles or type(ev['outputToggle']) is not bool:
            raise ValueError('invalid typed event state')
        if kind=='negative_latch':
            if before['G']==0 and before['Q']!=before['D']:
                raise ValueError('illegal transparent prestate')
            expected_q=after['D'] if after['G']==0 else before['Q']
        else:
            control='R' if kind=='rising_reset_dff' else 'S'
            forced=int(control=='S')
            if before[control]==active_level and before['Q']!=forced:
                raise ValueError('illegal forced prestate or control polarity')
            expected_q=(forced if after[control]==active_level else after['D']
                        if role=='C' and before['C']==0 else before['Q'])
        if after['Q']!=expected_q:
            raise ValueError('incorrect sequential transition or control polarity')
        toggle=before['Q'] != after['Q']
        if toggle != ev['outputToggle']: raise ValueError('inconsistent output toggle')
        if toggle:
            if kind!='negative_latch':
                if role==control:
                    raise ValueError('unsupported unpaired asynchronous output event; missing opposite Q edge is not zero')
                if role!='C' or before['C']!=0 or before[control]==active_level:
                    raise ValueError('unsupported FF output event pairing')
                held=((control,1-active_level),)
            elif role=='D' and before['G']==0 and after['G']==0:
                if before['Q']!=before['D'] or after['Q']!=after['D']:
                    raise ValueError('invalid transparent latch state')
                held=(('G',0),)
            elif role=='G' and before['G']==1 and after['G']==0:
                # Opening captures D; Q edge uniquely determines held D and old Q.
                if before['Q']==before['D'] or after['Q']!=before['D']:
                    raise ValueError('invalid opening latch state')
                held=()
            else: raise ValueError('unsupported output event pairing')
            edge='rise' if after['Q']==1 else 'fall'
            group=('output',role,held)
        else:
            held=tuple(sorted((k,v) for k,v in before.items() if k!=role))
            edge='rise' if after[role]==1 else 'fall'
            group=('input',role,held)
        bucket=groups.setdefault(group,{})
        if edge in bucket: raise ValueError('ambiguous event pair')
        bucket[edge]=ev['id']
    if any(set(g)!={'rise','fall'} for g in groups.values()):
        raise ValueError('unsupported single-edge or unmatched event group')
    return groups
