require 'json'
l=RBA::Layout.new
l.read('/input/candidate.gds')
raise 'one top cell required' unless l.top_cells.size == 1
c=l.top_cell
raise 'hierarchy unsupported' unless c.each_inst.to_a.empty?
raise 'DBU must be 0.00025 um' unless l.dbu == 0.00025
allowed=[[81,12],[64,20],[94,20],[65,44],[66,44],[67,20],[67,44],[68,20],[93,44],[68,5]]
l.layer_indexes.each do |i|
 info=l.get_info(i)
 r=RBA::Region.new(c.begin_shapes_rec(i))
 if [info.layer,info.datatype] == [68,5]
  c.shapes(i).each {|shape| raise 'non-text on label layer' unless shape.is_text?}
 else
  raise "unsupported geometry #{info.layer}/#{info.datatype}" unless r.is_empty? || allowed.include?([info.layer,info.datatype])
 end
end
reg=->(a,b) {i=l.find_layer(a,b);i ? RBA::Region.new(c.begin_shapes_rec(i)).merged : RBA::Region.new}
boundary=reg.call(81,12)
raise 'one rectangular boundary required' unless boundary.count == 1 && boundary.area == boundary.bbox.area && boundary.bbox.left == 0 && boundary.bbox.bottom == 0
well=reg.call(64,20)
raise 'one nwell required' unless well.count == 1
wb=well.bbox; bb=boundary.bbox
strip=RBA::Region.new(RBA::Box.new(bb.left,bb.top-1,bb.right,bb.top))
raise 'nwell does not span upper boundary' unless (strip-well).is_empty?
labels={}
i=l.find_layer(68,5)
raise 'missing supply labels' unless i
it=c.begin_shapes_rec(i)
while !it.at_end?
 s=it.shape
 if s.is_text?
  t=s.text
  raise 'unexpected or duplicate label' unless ['VDD','VSS'].include?(t.string) && !labels.key?(t.string)
  labels[t.string]=t.trans.disp
 end
 it.next
end
raise 'missing supply labels' unless labels.keys.sort==['VDD','VSS']
layers=[[65,44],[66,44],[67,20],[67,44],[68,20]]
nodes=[];bylayer={}
layers.each do |layer|
 bylayer[layer]=[]
 reg.call(*layer).each do |poly|
  n=nodes.length; nodes << {layer:layer,region:RBA::Region.new(poly),edges:[]}; bylayer[layer]<<n
 end
end
layers.each_cons(2) do |left,right|
 bylayer[left].each do |x|
  bylayer[right].each do |y|
   unless (nodes[x][:region] & nodes[y][:region]).is_empty?
    nodes[x][:edges]<<y;nodes[y][:edges]<<x
   end
  end
 end
end
owners={}
labels.each do |name,pt|
 point=RBA::Region.new(RBA::Box.new(pt.x-1,pt.y-1,pt.x+1,pt.y+1))
 hits=bylayer[[68,20]].select{|i| !(nodes[i][:region]&point).is_empty?}
 raise "#{name} label not on exactly one M1 component" unless hits.size==1
 box=nodes[hits[0]][:region].bbox
 edge=name=='VDD' ? bb.top : bb.bottom
 strip=RBA::Region.new(RBA::Box.new(bb.left,edge-1,bb.right,edge+1))
 raise "#{name} rail does not span boundary" unless (strip-nodes[hits[0]][:region]).is_empty?
 seen={hits[0]=>true};todo=[hits[0]]
 until todo.empty?
  nodes[todo.pop][:edges].each{|n| unless seen[n];seen[n]=true;todo<<n;end}
 end
 owners[name]=seen
end
raise 'supply short' unless (owners['VDD'].keys & owners['VSS'].keys).empty?
raise 'unconnected conductive component' unless nodes.each_index.all?{|n| owners['VDD'][n] || owners['VSS'][n]}
role=ENV.fetch('SUPPORT_ROLE')
raise 'invalid role' unless ['filler','tap'].include?(role)
if role=='filler'
 raise 'filler contains tap or contact geometry' unless layers[0..3].all?{|x|bylayer[x].empty?}
else
 raise 'tap count must be exactly two' unless bylayer[[65,44]].size==2
 implants={'VDD'=>reg.call(93,44),'VSS'=>reg.call(94,20)}
 bylayer[[65,44]].each do |n|
  tap=nodes[n][:region]
  matches=implants.keys.select{|k| (tap-implants[k]).is_empty?}
  raise 'tap doping ambiguous or missing' unless matches.size==1
  name=matches[0]
  raise 'n tap outside nwell' if name=='VDD' && !(tap-well).is_empty?
  raise 'p tap intersects nwell' if name=='VSS' && !(tap&well).is_empty?
  raise 'tap not connected to proper rail' unless owners[name][n]
 end
 raise 'both n and p taps required' unless implants.keys.all?{|name| bylayer[[65,44]].any?{|n| owners[name][n]}}
end
puts JSON.generate({status:'PHYSICAL_ONLY',role:role,top_cell:c.name,boundary_dbu:[boundary.bbox.left,boundary.bbox.bottom,boundary.bbox.right,boundary.bbox.top],dbu_um:l.dbu,conductive_components:nodes.size,standalone_lvs:'NOT_PERFORMED'})
