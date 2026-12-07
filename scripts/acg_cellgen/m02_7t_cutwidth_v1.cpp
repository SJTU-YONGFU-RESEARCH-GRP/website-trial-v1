// M02 static exact subset-DP. Input: N M, N widths(nm), M endpoint bitmasks.
// No native ACG generation; exhaustive 2^N states, N<=21, bounded by caller.
#include <algorithm>
#include <cstdint>
#include <iostream>
#include <limits>
#include <vector>
int main(){
 unsigned n,m;if(!(std::cin>>n>>m)||n==0||n>21||m>64)return 2;
 std::vector<unsigned>w(n),edges(m);for(auto&x:w)if(!(std::cin>>x)||x==0)return 2;
 unsigned count=1u<<n;for(auto&x:edges)if(!(std::cin>>x)||x>=count||x==0)return 2;
 std::vector<uint8_t> peak(count,255),last(count,255);std::vector<uint64_t>cost(count,std::numeric_limits<uint64_t>::max());peak[0]=0;cost[0]=0;
 for(unsigned mask=1;mask<count;++mask){
  unsigned cut=0;for(auto edge:edges){auto touched=mask&edge;if(touched&&touched!=edge)++cut;}
  for(unsigned rest=mask;rest;rest&=rest-1){unsigned i=__builtin_ctz(rest),prev=mask^(1u<<i);unsigned p=std::max<unsigned>(peak[prev],cut);uint64_t c=cost[prev]+uint64_t(cut)*w[i];
   if(p<peak[mask]||(p==peak[mask]&&c<cost[mask])){peak[mask]=p;cost[mask]=c;last[mask]=i;}
  }
 }
 std::vector<unsigned>order;unsigned full=count-1;for(unsigned mask=full;mask;){unsigned i=last[mask];if(i>=n)return 3;order.push_back(i);mask^=1u<<i;}std::reverse(order.begin(),order.end());
 std::cout<<"{\"stateCount\":"<<count<<",\"minimumPeakCutwidth\":"<<unsigned(peak[full])<<",\"weightedObjectiveNm\":"<<cost[full]<<",\"orderIndices\":[";
 for(unsigned i=0;i<n;++i)std::cout<<(i?",":"")<<order[i];std::cout<<"]}\n";
}
