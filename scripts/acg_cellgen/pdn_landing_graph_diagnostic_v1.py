"""Layered PG graph using same-layer shared edges and positive-area cuts."""
from pdn_landing_planner_v1 import box,connects
ORDER=('met1','via','met2','via2','met3','via3','met4','via4','met5')

def check(shapes,pg_nets,bin_size):
    if type(bin_size) is not int or bin_size<=0: raise ValueError('invalid bin size')
    if len(set(pg_nets))!=2: raise ValueError('two PG nets required')
    data=[]
    for s in shapes:
        if s.get('net') not in pg_nets: continue
        if s.get('layer') not in ORDER: raise ValueError('unknown layer')
        data.append(dict(s,box=box(s.get('box'))))
    parents=list(range(len(data))); buckets={}
    def find(i):
        while parents[i]!=i:
            parents[i]=parents[parents[i]]; i=parents[i]
        return i
    def union(i,j):
        i=find(i);j=find(j)
        if i!=j: parents[j]=i
    for i,a in enumerate(data):
        x0,y0,x1,y1=a['box']; hits=set()
        # Include both boundaries so touching edges share a bucket.
        cells=[(x,y) for x in range(x0//bin_size,x1//bin_size+1) for y in range(y0//bin_size,y1//bin_size+1)]
        rank=ORDER.index(a['layer'])
        layers=[ORDER[k] for k in (rank-1,rank+1) if 0<=k<len(ORDER)]
        if a['layer'].startswith('met'): layers.append(a['layer'])
        for cell in cells:
            for layer in layers: hits.update(buckets.get((layer,*cell),()))
        for j in hits:
            b=data[j]; d=abs(ORDER.index(a['layer'])-ORDER.index(b['layer']))
            dx=min(x1,b['box'][2])-max(x0,b['box'][0]); dy=min(y1,b['box'][3])-max(y0,b['box'][1])
            touch=(d==0 and a['layer'].startswith('met') and connects(a['box'],b['box'])) or (d==1 and dx>0 and dy>0)
            if touch:
                if a['net']!=b['net']: raise ValueError('opposite PG conductive contact')
                union(i,j)
        for cell in cells: buckets.setdefault((a['layer'],*cell),[]).append(i)
    result={}
    for net in pg_nets:
        seeds=[i for i,s in enumerate(data) if s['net']==net and s.get('seed') and s['layer']=='met1']
        if not seeds: raise ValueError('missing PG seed: '+net)
        targets={find(i) for i,s in enumerate(data) if s['net']==net and s['layer']=='met5'}
        missing=[i for i in seeds if find(i) not in targets]
        groups={}
        for i in missing: groups.setdefault(find(i),[]).append(i)
        examples=[]
        for root,idxs in list(groups.items())[:12]:
            members=[s for i,s in enumerate(data) if find(i)==root]
            counts={layer:sum(s['layer']==layer for s in members) for layer in ORDER}
            bounds=[min(s['box'][0] for s in members),min(s['box'][1] for s in members),max(s['box'][2] for s in members),max(s['box'][3] for s in members)]
            examples.append({'seedCount':len(idxs),'seeds':[data[i] for i in idxs[:5]],'componentShapeCount':len(members),'componentLayers':counts,'componentBounds':bounds})
        result[net]={'seedCount':len(seeds),'unconnectedSeedIndexes':missing,'allSeedsReachMet5':not missing,'unconnectedComponentCount':len(groups),'componentExamples':examples}
    return result
