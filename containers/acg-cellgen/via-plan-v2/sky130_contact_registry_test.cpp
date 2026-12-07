#include "Sky130ContactRegistry.h"
#include <cassert>
using namespace sky130_contact;
int main() {
    z3::context c; z3::solver s(c); Registry registry(c);
    auto candidate=[](const char* net, SiteKind kind, int x) { return Candidate{net,kind,x,165,{
        {Layer::Licon,{x-85,80,x+85,250}}, {Layer::LocalInterconnect,{x-165,0,x+165,330}},
        {Layer::Mcon,{x-85,80,x+85,250}}, {Layer::Metal1,{x-145,20,x+145,310}}}}; };
    Candidate a=candidate("A",SiteKind::Diffusion,165);
    Candidate b=candidate("B",SiteKind::Power,465);
    Rect supportA={20,20,310,310}, supportB={320,20,610,310};
    z3::expr source1=c.bool_const("source1"), source2=c.bool_const("source2");
    assert(registry.offer(s,"A-site",a,supportA,{},source1)); assert(registry.offer(s,"A-site",a,supportA,{},source2));
    assert(registry.offer(s,"fixed-rail",b,supportB,{},c.bool_val(true)));
    assert(registry.size()==2); registry.add_conflicts(s);
    s.push(); s.add(source1); assert(s.check()==z3::unsat); s.pop();
    s.push(); s.add(source2); assert(s.check()==z3::unsat); s.pop();
    s.add(!source1 && !source2); assert(s.check()==z3::sat);
    z3::solver bad(c); Registry checked(c); z3::expr choose=c.bool_const("illegal");
    assert(!checked.offer(bad,"bad",a,{0,0,1,1},{},choose));
    bad.add(choose); assert(bad.check()==z3::unsat);
    bool rejected=false;
    try { registry.offer(s,"late",b,supportB,{},c.bool_val(true)); } catch (const std::logic_error&) { rejected=true; }
    assert(rejected);
    z3::solver wireSolver(c); Registry wires(c); z3::expr selected=c.bool_const("selected");
    assert(wires.offer(wireSolver,"wire-site",a,supportA,{},selected));
    z3::expr wire=c.bool_const("wire");
    wires.offer_metal_wire("B",{420,20,560,310},wire);
    wires.add_conflicts(wireSolver);
    wireSolver.push(); wireSolver.add(selected && wire); assert(wireSolver.check()==z3::unsat); wireSolver.pop();
    wireSolver.add(selected && !wire); assert(wireSolver.check()==z3::sat);
    z3::solver sameNetSolver(c); Registry sameNet(c);
    assert(sameNet.offer(sameNetSolver,"same",a,supportA,{},selected));
    sameNet.offer_metal_wire("A",{420,20,560,310},wire); // 110 nm gap, still illegal
    sameNet.add_conflicts(sameNetSolver);
    sameNetSolver.add(selected && wire); assert(sameNetSolver.check()==z3::unsat);
    // A fixed bridge makes the same-net pad/rail a single continuous union.
    z3::solver bridgeSolver(c); Registry bridged(c);
    assert(bridged.offer(bridgeSolver,"pad",a,supportA,{},c.bool_val(true)));
    bridged.offer_metal_wire("A",{0,340,330,480},c.bool_val(true));
    bridged.offer_metal_wire("A",{20,280,310,360},c.bool_val(true));
    bridged.add_conflicts(bridgeSolver); assert(bridgeSolver.check()==z3::sat);
    // A valid offered site may conflict but must not be emitted unless its
    // actual activation is true in the solved model.
    std::map<int,Candidate> offered{{1,a},{2,b}}; std::set<int> chosen{1};
    retain_selected(offered,chosen);
    assert(offered.count(1)==1 && offered.count(2)==0);
    bool missing=false;
    try { retain_selected(offered,std::set<int>{2}); } catch (const std::runtime_error&) { missing=true; }
    assert(missing);
    Registry mismatch(c);
    assert(mismatch.offer(s,"site",a,supportA,{},source1));
    rejected=false;
    try { mismatch.offer(s,"site",b,supportB,{},source2); } catch (const std::invalid_argument&) { rejected=true; }
    assert(rejected);
    z3::solver vs(c); Registry vr(c); auto va=plan_via1("A",500,500);
    assert(vr.offer_via(vs,"v",va,selected));
    vr.offer_metal_wire("B",{700,340,840,660},wire,Layer::Metal2);
    vr.add_conflicts(vs); vs.add(selected && wire); assert(vs.check()==z3::unsat);

}
