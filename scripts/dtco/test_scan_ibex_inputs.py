"""Tests use explicitly synthetic fixture data, including generated GDS."""
import hashlib
import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("scan_ibex_inputs", Path(__file__).with_name("scan_ibex_inputs.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def frozen(path):
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


class MappedVerilog(unittest.TestCase):
    def test_yosys_attributes_hierarchy_and_unknown_leaf(self):
        netlist = r''' (* abc9_script = "+&dch;&nf -R 5;" *)
module \\HELPER[0] (a, y);
  (* src = "input.v:1" *) input a;
  output y;
  (* src = "input.v:2" *) INV i (.A(a), .Y(y));
endmodule
module top(a, y);
  input a; output y;
  \\HELPER[0] helper (.a(a), .y(y));
endmodule''' 
        # Yosys escaped identifiers begin with exactly one backslash.
        netlist = netlist.replace("\\\\", "\\")
        self.assertEqual(mod.mapped_masters(netlist, {"INV"}), {"INV"})
        self.assertEqual(mod.mapped_masters(netlist.replace("INV i", "STOCK i"), {"INV"}), {"STOCK"})
        with self.assertRaisesRegex(ValueError, "library-shadowing"):
            mod.mapped_masters(netlist, {"INV", "HELPER[0]"})
        with self.assertRaisesRegex(ValueError, "Malformed"):
            mod.mapped_masters(netlist.replace('(* src = "input.v:2" *)', '(* src = "input.v:2"'), {"INV"})


@unittest.skipUnless(shutil.which("klayout"), "KLayout is not installed")
class IbexClosureAudit(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.lib = self.root / "fixture.lib"
        self.lef = self.root / "fixture.lef"
        self.gds = self.root / "fixture.gds"
        self.net = self.root / "fixture.v"
        self.def_file = self.root / "fixture.def"
        self.lib.write_text("library(x) { cell(INV) { area : 2; } cell(DFF) { area : 2; } }")
        self.lef.write_text("MACRO INV\n SIZE 1 BY 2 ;\nEND INV\nMACRO DFF\n SIZE 1 BY 2 ;\nEND DFF\nMACRO TAP\n SIZE 1 BY 1 ;\nEND TAP\n")
        self.net.write_text("module ibex_core(a, z);\ninput a; output z;\nINV i (.A(a), .Z(z));\nDFF d (.D(a), .Q(z));\nendmodule\n")
        self.def_file.write_text("COMPONENTS 2 ;\n- i INV + PLACED ( 0 0 ) N ;\n- t TAP + PLACED ( 0 0 ) N ;\nEND COMPONENTS\n")
        macro = self.root / "make_fixture.py"
        macro.write_text("import pya\nl=pya.Layout()\nfor n in ['INV','DFF','TAP']:\n c=l.create_cell(n)\n c.shapes(l.layer(1,0)).insert(pya.Box(0,0,100,100))\nl.write(" + repr(str(self.gds)) + ")\n")
        subprocess.run([shutil.which("klayout"), "-b", "-r", str(macro)], check=True, capture_output=True)
        self.manifest = {
            "customLibertyFiles": [frozen(self.lib)], "customLefFiles": [frozen(self.lef)],
            "customGdsFiles": [frozen(self.gds)], "klayout": frozen(Path(shutil.which("klayout"))),
            "supportMasters": ["TAP"],
            "resolvedConfig": {key: [str(self.lib)] for key in ["BC_LIB_FILES", "WC_LIB_FILES", "TC_LIB_FILES", "LIB_FILES"]},
            "mappedVerilog": frozen(self.net), "physicalDef": frozen(self.def_file),
        }
        self.manifest["resolvedConfig"].update({"SC_LEF": [str(self.lef)], "GDS_FILES": [str(self.gds)], "DFF_LIB_FILE": [str(self.lib)], "ADDITIONAL_LIBS": [], "ADDITIONAL_LEFS": [], "ADDITIONAL_GDS": []})

    def tearDown(self):
        self.temp.cleanup()

    def test_complete_closure_with_real_klayout(self):
        result = mod.audit(self.manifest)
        self.assertTrue(result["ok"])
        self.assertFalse(result["nativeFlowExecuted"])
        self.assertIn("requires linkage", result["geometryProvenance"])
        self.assertEqual(result["mappedMasters"], ["DFF", "INV"])

    def test_referenced_master_is_valid_but_empty_master_is_not(self):
        macro = self.root / "hierarchy.py"
        macro.write_text("import pya\nl=pya.Layout()\n"
            "for n in ['INV','DFF','TAP']:\n c=l.create_cell(n)\n c.shapes(l.layer(1,0)).insert(pya.Box(0,0,100,100))\n"
            "p=l.create_cell('PARENT')\np.insert(pya.CellInstArray(l.cell('INV').cell_index(), pya.Trans()))\n"
            "l.write(" + repr(str(self.gds)) + ")\n")
        subprocess.run([shutil.which("klayout"), "-b", "-r", str(macro)], check=True, capture_output=True)
        self.manifest["customGdsFiles"] = [frozen(self.gds)]
        self.assertTrue(mod.audit(self.manifest)["ok"])
        macro.write_text("import pya\nl=pya.Layout()\n"
            "for n in ['INV','DFF']:\n c=l.create_cell(n)\n c.shapes(l.layer(1,0)).insert(pya.Box(0,0,100,100))\n"
            "l.create_cell('TAP')\nl.write(" + repr(str(self.gds)) + ")\n")
        subprocess.run([shutil.which("klayout"), "-b", "-r", str(macro)], check=True, capture_output=True)
        self.manifest["customGdsFiles"] = [frozen(self.gds)]
        with self.assertRaisesRegex(ValueError, "nonempty GDS cell.*TAP"):
            mod.audit(self.manifest)

    def test_rejects_stock_extra_and_hash_mismatch(self):
        self.manifest["resolvedConfig"]["BC_LIB_FILES"].append(str(self.lef))
        with self.assertRaisesRegex(ValueError, "differs from frozen"): mod.audit(self.manifest)
        self.manifest["resolvedConfig"]["BC_LIB_FILES"].pop()
        self.lib.write_text(self.lib.read_text() + " ")
        with self.assertRaisesRegex(ValueError, "SHA256 mismatch"): mod.audit(self.manifest)

    def test_rejects_missing_support_area_mismatch_and_unapproved_mapped(self):
        self.manifest["supportMasters"].append("MISSING")
        with self.assertRaisesRegex(ValueError, "Missing LEF or nonempty GDS"): mod.audit(self.manifest)
        self.manifest["supportMasters"].pop()
        self.lib.write_text("library(x) { cell(INV) { area : 3; } cell(DFF) { area : 2; } }")
        self.manifest["customLibertyFiles"] = [frozen(self.lib)]
        with self.assertRaisesRegex(ValueError, "area mismatch"): mod.audit(self.manifest)
        self.lib.write_text("library(x) { cell(INV) { area : 2; } cell(DFF) { area : 2; } }")
        self.manifest["customLibertyFiles"] = [frozen(self.lib)]
        self.net.write_text("module ibex_core(a); input a; STOCK i (.A(a)); endmodule")
        self.manifest["mappedVerilog"] = frozen(self.net)
        with self.assertRaisesRegex(ValueError, "missing from custom Liberty"): mod.audit(self.manifest)

    def test_exact_stock_discrepancy_is_evidenced_and_tampering_rejected(self):
        self.lib.write_text("library(x) { cell(INV) { area : 2; } cell(DFF) { area : 2.1; } }")
        self.manifest["customLibertyFiles"] = [frozen(self.lib)]
        self.manifest["supportMasters"].append("DFF")
        entry = {"cell": "DFF", "libertyAreaUm2": "2.1", "lefAreaUm2": "2", "reason": "Source discrepancy", "libertySha256": frozen(self.lib)["sha256"], "lefSha256": frozen(self.lef)["sha256"]}
        with self.assertRaisesRegex(ValueError, "area mismatch"):
            mod.audit(self.manifest)
        self.manifest["stockAreaDiscrepancies"] = [entry]
        self.assertEqual(mod.audit(self.manifest)["stockAreaDiscrepancies"], [entry])
        entry["lefAreaUm2"] = "2.01"
        with self.assertRaisesRegex(ValueError, "area mismatch"):
            mod.audit(self.manifest)
        entry["lefAreaUm2"] = "2"
        entry["lefSha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "area mismatch"):
            mod.audit(self.manifest)
        entry["lefSha256"] = frozen(self.lef)["sha256"]
        self.manifest["supportMasters"].remove("DFF")
        with self.assertRaisesRegex(ValueError, "non-teaching support"):
            mod.audit(self.manifest)
        entry["cell"] = "sky130_fd_sc_hd__inv_1"
        self.manifest["supportMasters"].append(entry["cell"])
        with self.assertRaisesRegex(ValueError, "non-teaching support"):
            mod.audit(self.manifest)

    def test_rejects_unapproved_physical_master(self):
        self.def_file.write_text("COMPONENTS 1 ; - i STOCK + PLACED ( 0 0 ) N ; END COMPONENTS")
        self.manifest["physicalDef"] = frozen(self.def_file)
        with self.assertRaisesRegex(ValueError, "unapproved masters"): mod.audit(self.manifest)


if __name__ == "__main__":
    unittest.main()
