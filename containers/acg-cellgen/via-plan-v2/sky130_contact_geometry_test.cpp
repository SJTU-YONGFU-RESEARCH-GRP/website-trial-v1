#include "Sky130GeometryPlan.h"
#include "Sky130ActivePlan.h"
#include "Sky130BodyTapPlan.h"
#include "Sky130FixedLayerPlan.h"
#include <cassert>
using namespace sky130_contact;
int main() {
    assert(plan_fixed_layers(-145,945,2295,2700,100,650,1000).feasible);
    assert(!plan_fixed_layers(-145,945,2295,2100,100,650,1000).feasible);
    const auto ntap7=body_tap_plan(false,2000,2100);
    assert(ntap7.contact.support.y0 == 1365 && stack_enclosed(ntap7.contact.contact,ntap7.contact.support));
    const auto ptap=body_tap_plan(true,2000,2700);
    const auto ntap=body_tap_plan(false,2000,2700);
    assert(stack_enclosed(ptap.contact.contact,ptap.contact.support));
    assert(stack_enclosed(ntap.contact.contact,ntap.contact.support));
    assert(ptap.contact.contact.net == "VSS" && ntap.contact.contact.net == "VDD");
    assert(ptap.contact.support.y1 == 845 && ntap.contact.support.y0 == 1855);
    assert(ptap.implant_layer == 94 && ntap.implant_layer == 93);
    for (const auto& shape : ptap.contact.contact.shapes) assert(on_grid(shape.rect));
    for (const auto& shape : ntap.contact.contact.shapes) assert(on_grid(shape.rect));
    auto od=active_polygons({300,500,0,400},false,2700,100,470,150,305);
    assert(od.size()==2);
    assert(polygon_intersects_rect(od[0], {-100,100,100,400}));
    assert(!polygon_intersects_rect(od[0], {-100,500,100,600}));
    assert(polygon_contains_rect(od[0], {-100,100,100,400}));
    assert(!polygon_contains_rect(od[0], {-100,100,100,500})); // excludes height step
    assert(!polygon_contains_rect(od[0], {-100,100,1600,300})); // excludes dummy gap
    auto sd = plan_diffusion_contact("Y", SiteKind::Diffusion, 500, 100, {355,200,645,500}, 290);
    assert(sd && sd->contact.center_y == 345 && sd->metal_stub);
    assert(sd->metal_stub->y0 == -45 && sd->metal_stub->y1 == 490);
    assert(!plan_diffusion_contact("Y", SiteKind::Diffusion, 500, 100, {355,200,645,485}, 290));
    auto gate = plan_gate_contact("A",500,400,300,1000);
    assert(gate && gate->contact.center_y == 680 && gate->metal_stub && gate->metal_stub->y0 == 255);
    bool npc_found=false; for (const auto& shape : gate->contact.shapes) if (shape.layer==Layer::Npc) {
        npc_found=true; assert(enclosed(shape.rect,{415,595,585,765},100));
    } assert(npc_found);
    assert(!plan_gate_contact("A",500,400,300,620));
    assert(on_grid({0, 0, 170, 170}));
    assert(!on_grid({0, 0, 171, 170}));
    assert(enclosed({0, 0, 330, 330}, {80, 80, 250, 250}, 80));
    assert(!enclosed({0, 0, 325, 330}, {80, 80, 250, 250}, 80));
    Rect landing{0, 0, 330, 330};
    assert(clearance_conflict(landing, {495, 0, 825, 330}, 170));
    assert(!clearance_conflict(landing, {500, 0, 830, 330}, 170));
    assert(clearance_conflict({0,0,100,100}, {200,200,300,300}, 150));
    assert(!clearance_conflict({0,0,100,100}, {220,220,320,320}, 150));
    assert(clearance_conflict({0,0,100,100}, {100,0,200,100}, 0));
    Candidate valid{"VSS", SiteKind::Diffusion, 165, 165, {
        {Layer::Licon, {80,80,250,250}}, {Layer::LocalInterconnect, {0,0,330,330}},
        {Layer::Mcon, {80,80,250,250}}, {Layer::Metal1, {20,20,310,310}}}};
    assert(stack_enclosed(valid, {20,20,310,310}));
    assert(!stack_enclosed(valid, {25,20,310,310}));
    assert(!clear_of_obstacles(valid, {{Layer::Poly, {300,80,450,250}}}));
    assert(clear_of_obstacles(valid, {{Layer::Poly, {305,80,455,250}}}));
    valid.shapes.pop_back(); assert(!stack_enclosed(valid, {20,20,310,310}));
    Candidate a{"A", SiteKind::Gate, 0, 0, {{Layer::LocalInterconnect, landing}}};
    Candidate b{"B", SiteKind::Diffusion, 0, 0, {{Layer::LocalInterconnect, {495,0,825,330}}}};
    assert(candidate_conflict(a,b));
    b.net = "A"; assert(candidate_conflict(a,b)); // same net, 165 nm gap
    b.shapes[0].rect = {300,0,630,330}; assert(!candidate_conflict(a,b)); // merged
    b.net.clear(); assert(candidate_conflict(a,b));
    a.shapes = {{Layer::Licon, {0,0,170,170}}};
    b.net = "A"; b.shapes = {{Layer::Licon, {300,0,470,170}}};
    assert(candidate_conflict(a,b));
    a.kind = SiteKind::Gate; a.shapes = {{Layer::Licon,{0,0,170,170}}};
    b.kind = SiteKind::Diffusion; b.shapes = {{Layer::Diffusion,{400,0,500,170}}};
    assert(candidate_conflict(a,b)); assert(candidate_conflict(b,a));
    b.shapes[0].rect = {405,0,505,170}; assert(!candidate_conflict(a,b));
    auto via=plan_via1("A",500,500); assert(valid_via1(via));
    assert(via.shapes[0].rect.x1-via.shapes[0].rect.x0==150);
    assert(enclosed(via.shapes[1].rect,via.shapes[0].rect,55));
    assert(enclosed(via.shapes[2].rect,via.shapes[0].rect,55));
    auto other=plan_via1("B",800,500); assert(candidate_conflict(via,other));
    other=plan_via1("B",1000,500); assert(!candidate_conflict(via,other));
    via.shapes[0].rect.x0++; assert(!valid_via1(via));

}
