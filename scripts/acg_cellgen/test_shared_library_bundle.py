import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name('shared_library_bundle.py')


def ref(path):
    return {'path':str(path), 'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        gen = self.root/'generate.py'
        gen.write_text('''import pya\nl=pya.Layout();l.dbu=0.00025 if name == 'research' else 0.001\nc=l.create_cell(name); c.shapes(l.layer(68,20)).insert(pya.Box(0,0,100,100))\nif name == 'research':\n child=l.create_cell('research_child'); child.shapes(l.layer(68,20)).insert(pya.Box(0,0,20,20)); child.shapes(l.layer(68,251)).insert(pya.Text('A',pya.Trans(10,10))); c.insert(pya.CellInstArray(child.cell_index(),pya.Trans(1,False,200,0),pya.Vector(40,0),pya.Vector(0,0),2,1))\nl.write(out)\n''')
        for name in ('official', 'research'):
            gds=self.root/(name+'.gds')
            subprocess.run(['klayout','-b','-r',str(gen),'-rd','name='+name,'-rd','out='+str(gds)],check=True,capture_output=True)
            (self.root/(name+'.lef')).write_text('MACRO '+name+'\nEND '+name+'\n')
            (self.root/(name+'.lib')).write_text('library(test) { cell('+name+') { area : 1; } }')
        for name, value in [('layers',{'schemaVersion':'acg.gds.allowed-layers.v1','allowedPairs':[[68,20],[68,251]]}),('semantic',{}),('pv',{})]:
            (self.root/(name+'.json')).write_text(json.dumps(value))
        (self.root/'tech.lef').write_text('VERSION 5.8 ;\n')
        self.req={'schemaVersion':'acg.shared-gds.request.v1','operation':'prepare','diagnosticOnly':True,
                  'layerInventory':ref(self.root/'layers.json'),'techLef':ref(self.root/'tech.lef'),
                  'semanticInventory':ref(self.root/'semantic.json'),'pvInventory':ref(self.root/'pv.json'),
                  'outputGds':str(self.root/'bundle.gds'),'evidence':str(self.root/'proof.json'),
                  'branches':{name:{'gds':ref(self.root/(name+'.gds')),'lef':ref(self.root/(name+'.lef')),'liberty':ref(self.root/(name+'.lib')),'masters':[name],'logicalMasters':[name]} for name in ('official','research')}}

    def run_request(self, req):
        p=self.root/'request.json'; p.write_text(json.dumps(req))
        return subprocess.run(['klayout','-b','-r',str(SCRIPT),'-rd','request='+str(p)],capture_output=True,text=True)

    def test_shared_bundle_and_stream_foreign_rejection(self):
        r=self.run_request(self.req); self.assertEqual(r.returncode,0,r.stderr)
        proof=json.loads((self.root/'proof.json').read_text()); self.assertFalse(proof['eligibleForFlow'])
        check=self.root/'check_dbu.py'; check.write_text('import pya\nl=pya.Layout();l.read(bundle)\nassert abs(l.dbu - 0.00025) < 1e-12\nassert l.cell("official").bbox().width() == 400\nassert l.cell("research").bbox().width() == 240\n')
        subprocess.run(['klayout','-b','-r',str(check),'-rd','bundle='+str(self.root/'bundle.gds')],check=True,capture_output=True)
        gen=self.root/'stream.py'; gen.write_text('''import pya\nl=pya.Layout();l.read(bundle); top=l.create_cell("chip"); top.insert(pya.CellInstArray(l.cell(master).cell_index(),pya.Trans()))\nnew=pya.Layout();new.dbu=l.dbu; new.create_cell("chip").copy_tree(top);new.write(out)\n''')
        stream=self.root/'stream.gds'; subprocess.run(['klayout','-b','-r',str(gen),'-rd','bundle='+str(self.root/'bundle.gds'),'-rd','master=research','-rd','out='+str(stream)],check=True,capture_output=True)
        request={'operation':'verify-stream','bundleEvidence':ref(self.root/'proof.json'),'bundleGds':ref(self.root/'bundle.gds'),'streamGds':ref(stream),'branch':'research','top':'chip','designCells':['chip'],'evidence':str(self.root/'stream-proof.json')}
        r=self.run_request(request); self.assertEqual(r.returncode,0,r.stderr)
        request['branch']='official'; request['evidence']=str(self.root/'bad-proof.json')
        self.assertNotEqual(self.run_request(request).returncode,0)
        tamper=self.root/'tamper.py'; tamper.write_text('import pya\nl=pya.Layout();l.read(source)\nl.cell("research").shapes(l.layer(68,20)).insert(pya.Box(200,200,300,300))\nl.write(out)\n')
        changed=self.root/'tampered.gds'
        subprocess.run(['klayout','-b','-r',str(tamper),'-rd','source='+str(stream),'-rd','out='+str(changed)],check=True,capture_output=True)
        request.update(branch='research',streamGds=ref(changed),evidence=str(self.root/'tampered-proof.json'))
        self.assertNotEqual(self.run_request(request).returncode,0)

    def test_collision_and_missing_master_rejected(self):
        self.req['branches']['research']['gds']=self.req['branches']['official']['gds']
        self.assertNotEqual(self.run_request(self.req).returncode,0)
        self.req['branches']['research']['gds']=ref(self.root/'research.gds')
        self.req['branches']['research']['masters']=['absent']
        self.assertNotEqual(self.run_request(self.req).returncode,0)

    def test_shared_tech_site_union_and_conflict(self):
        (self.root/'tech.lef').write_text('SITE base\n CLASS CORE ;\n SIZE 1 BY 1 ;\nEND base\nEND LIBRARY\n')
        (self.root/'official.lef').write_text('MACRO official\n SITE base ;\nEND official\n')
        (self.root/'research.lef').write_text('SITE rs\n CLASS CORE ;\n SIZE 1 BY 2 ;\nEND rs\nMACRO research\n SITE rs ;\nEND research\n')
        request={'schemaVersion':'acg.shared-tech-lef.request.v1','operation':'prepare-tech-lef','diagnosticOnly':True,'techLef':ref(self.root/'tech.lef'),
                 'branches':{n:{'lef':ref(self.root/(n+'.lef')),'masters':[n]} for n in ('official','research')},'outputLef':str(self.root/'merged.lef'),'evidence':str(self.root/'site-proof.json')}
        result=self.run_request(request);self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('SITE rs', (self.root/'merged.lef').read_text())
        proof=json.loads((self.root/'site-proof.json').read_text());self.assertFalse(proof['eligibleForFlow'])
        self.assertEqual(proof['selectedMacroSites']['research']['research'],'rs')
        (self.root/'official.lef').write_text('SITE rs\n CLASS CORE ;\n SIZE 9 BY 9 ;\nEND rs\nMACRO official\n SITE base ;\nEND official\n')
        request['branches']['official']['lef']=ref(self.root/'official.lef');request['outputLef']=str(self.root/'bad.lef');request['evidence']=str(self.root/'bad-site.json')
        self.assertNotEqual(self.run_request(request).returncode,0)

    def test_unknown_layer_and_tampering_rejected(self):
        (self.root/'layers.json').write_text(json.dumps({'schemaVersion':'acg.gds.allowed-layers.v1','allowedPairs':[[69,20]]}))
        self.req['layerInventory']=ref(self.root/'layers.json')
        self.assertNotEqual(self.run_request(self.req).returncode,0)
        self.req['techLef']['sha256']='0'*64
        self.assertNotEqual(self.run_request(self.req).returncode,0)


if __name__ == '__main__': unittest.main()
