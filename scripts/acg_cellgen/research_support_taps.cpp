// Experimental zero-device tap adapter against hash-verified native headers.
#include "Sky130BodyTapPlan.h"
#include <iostream>
#include <stdexcept>
#include <string>
using namespace sky130_contact;
int main(int argc,char** argv) {
 if(argc!=3) return 2;
 int cx=std::stoi(argv[1]),height=std::stoi(argv[2]);
 if(cx<330 || cx%5 || (height!=2100 && height!=2700)) return 3;
 auto out=[](int l,int d,const Rect& r,const std::string& net) {
  if(!valid_rect(r)||!on_grid(r)) throw std::runtime_error("invalid native rectangle");
  std::cout<<l<<" "<<d<<" "<<r.x0<<" "<<r.y0<<" "<<r.x1<<" "<<r.y1<<" "<<net<<"\n";
 };
 for(bool p:{true,false}) {
  auto t=body_tap_plan(p,cx,height);
  if(!stack_enclosed(t.contact.contact,t.contact.support)) return 4;
  const auto& net=t.contact.contact.net;
  out(t.implant_layer,p?20:44,t.implant,net);
  for(const auto& s:t.contact.contact.shapes) {
   int l=0,d=0;
   switch(s.layer) {
    case Layer::Diffusion:l=65;d=44;break;
    case Layer::Licon:l=66;d=44;break;
    case Layer::LocalInterconnect:l=67;d=20;break;
    case Layer::Mcon:l=67;d=44;break;
    case Layer::Metal1:l=68;d=20;break;
    default:return 5;
   }
   out(l,d,s.rect,net);
  }
 }
}
