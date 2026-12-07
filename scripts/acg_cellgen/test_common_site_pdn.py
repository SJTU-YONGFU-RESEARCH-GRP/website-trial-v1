import copy
import unittest
from common_site_pdn import derive_geometry


def inputs():
    layers = {'m1': {'level':2,'direction':'HORIZONTAL','minWidth':140,'grid':5}}
    m = {'name':'cell','width':900,'height':2700,'origin':[0,0], 'site':'research',
         'siteWidth':30,'siteHeight':2700,'symmetryX':False,'symmetryY':False,
         'pg':[{'name':'VDD','kind':'POWER','rectangles':[['m1',60,2630,600,2770],['m1',600,2555,800,2845]]},
               {'name':'VSS','kind':'GROUND','rectangles':[['m1',60,-70,800,70]]}]}
    return [m], layers


class CommonSitePdnTests(unittest.TestCase):
    def test_segmented_and_overhanging_rail(self):
        r=derive_geometry(*inputs())
        self.assertEqual(r['rail']['widthDbu'],140)
        self.assertEqual(r['rail']['sameNetPitchDbu'],5400)
        self.assertFalse(r['eligibleForFlow'])
        self.assertEqual(len(r['edgeRailEvidence']['cell']['POWER']['rectangles']),2)
        self.assertEqual(r['edgeRailEvidence']['cell']['POWER']['uncoveredXIntervalsDbu'],[[0,60],[800,900]])

    def test_derived_not_hd_constants(self):
        masters,layers=inputs(); m=masters[0]
        m.update(name='other',site='different',height=2720,siteHeight=2720,siteWidth=20)
        m['pg'][0]['rectangles']=[['m1',0,2480,900,2960]]
        m['pg'][1]['rectangles']=[['m1',0,-240,900,240]]
        r=derive_geometry(masters,layers)
        self.assertEqual(r['rail']['widthDbu'],480)
        self.assertEqual(r['rail']['sameNetPitchDbu'],5440)

    def test_double_height_top_ground_and_middle_power(self):
        masters,layers=inputs()
        double=copy.deepcopy(masters[0])
        double.update(name='double',height=5400)
        double['pg'][1]['rectangles']=[['m1',60,5330,800,5470]]
        r=derive_geometry(masters+[double],layers)
        self.assertEqual(r['edgeRailEvidence']['double']['GROUND']['edge'],5400)
        self.assertEqual(r['rail']['groundEdgeDbu'],0)
        double['pg'][1]['rectangles'].append(['m1',0,2630,800,2770])
        with self.assertRaisesRegex(ValueError,'no common'):
            derive_geometry(masters+[double],layers)

    def test_mixed_sites_rejected(self):
        masters,layers=inputs(); m=copy.deepcopy(masters[0]);m['name']='b';m['site']='other'
        with self.assertRaisesRegex(ValueError,'different sites'): derive_geometry(masters+[m],layers)

    def test_no_supply_fallback(self):
        masters,layers=inputs();masters[0]['pg'].pop()
        with self.assertRaisesRegex(ValueError,'missing power/ground'): derive_geometry(masters,layers)

    def test_width_below_technology_rejected(self):
        masters,layers=inputs(); layers['m1']['minWidth']=150
        with self.assertRaisesRegex(ValueError,'minimum width'): derive_geometry(masters,layers)

    def test_rail_polarity_disagreement_rejected(self):
        masters,layers=inputs();m=copy.deepcopy(masters[0]);m['name']='b'
        for p in m['pg']: p['kind']='GROUND' if p['kind']=='POWER' else 'POWER'
        with self.assertRaisesRegex(ValueError,'no common'): derive_geometry(masters+[m],layers)

    def test_nonzero_origin_is_explicit_gap(self):
        masters,layers=inputs();masters[0]['origin']=[3,0]
        with self.assertRaisesRegex(ValueError,'nonzero'): derive_geometry(masters,layers)

    def test_unsupported_site_multiple_rejected(self):
        masters,layers=inputs();masters[0]['width']=901
        with self.assertRaisesRegex(ValueError,'site geometry'): derive_geometry(masters,layers)

    def test_ambiguous_supply_pin_rejected(self):
        masters,layers=inputs();masters[0]['pg'].append(copy.deepcopy(masters[0]['pg'][0]))
        with self.assertRaisesRegex(ValueError,'ambiguous supply'): derive_geometry(masters,layers)

    def test_vertical_only_layer_rejected(self):
        masters,layers=inputs();layers['m1']['direction']='VERTICAL'
        with self.assertRaisesRegex(ValueError,'missing power/ground'): derive_geometry(masters,layers)

    def test_empty_rejected(self):
        with self.assertRaisesRegex(ValueError,'no selected'): derive_geometry([], {})


if __name__=='__main__': unittest.main()
