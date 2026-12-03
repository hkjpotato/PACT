"""Offline experimental gate tests; Tcl commands are fixtures, never Vivado."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from FDAgents import measurement as m


def report(raw=36, macro=36, certified=36, physical=0, errors=0, critical=0):
    return f'FDAGENTS_RAW_UNPLACED_PRIMITIVES:{raw}\nFDAGENTS_MACRO_UNPLACED_PRIMITIVES:{macro}\nFDAGENTS_CERTIFIED_MACROS:{certified}\nFDAGENTS_UNPLACED_PRIMITIVES:{physical}\nFDAGENTS_DRC_BITSTREAM:1\nFDAGENTS_DRC_ERRORS:{errors}\nFDAGENTS_DRC_CRITICAL:{critical}\n'


class PlacementTests(unittest.IsolatedAsyncioTestCase):
    async def check(self, text, gate='non-macro'):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'fixture.dcp';source.write_bytes(b'OFFLINE INPUT')
            calls=[]
            class MCP:
                async def call_vivado(self,name,args,**kwargs):
                    calls.append((name,args));return text if name=='run_tcl' else ''
                async def get_clock_period(self,*a,**kw):return 2.
                async def get_wns(self,*a,**kw):return .1
            with patch.dict(os.environ,{'PACT_PLACEMENT_GATE':gate,'PACT_VIVADO_BACKEND':'vsession','PACT_VSESSION_PROFILE':'optimizer-native','PACT_VIVADO_ONLY':'1'}), \
                 patch.object(m,'parse_timing_summary_static',return_value={'tns':0,'whs':.1,'wpws':.1}), \
                 patch.object(m,'parse_route_status_static',return_value={'routed_ok':True}), \
                 patch.object(m.legality,'check_result',return_value=SimpleNamespace(ok=True,reason='')):
                result=await m.measure_candidate(MCP(),source,SimpleNamespace(get=lambda k,d:d))
            return result,calls

    async def test_strict_unchanged(self):
        result,calls=await self.check('FDAGENTS_UNPLACED_PRIMITIVES:36','strict')
        self.assertFalse(result['placed_legal']);self.assertEqual(result['unplaced_primitives'],36)
        self.assertNotIn('measurement_extra',result)
        self.assertNotIn('report_drc',calls[-1][1]['command'])

    async def test_optin_and_drc_required(self):
        result,calls=await self.check(report())
        self.assertTrue(result['placed_legal']);self.assertTrue(result['measurement_complete'])
        self.assertEqual(result['unplaced_primitives'],0)
        self.assertEqual(result['measurement_extra']['raw_unplaced_primitives'],36)
        self.assertIn('placement_profile.tcl', calls[-1][1]['command'])
        self.assertIn('report_drc -ruledecks bitstream_checks', calls[-1][1]['command'])
        for text in [report(errors=1),report(critical=1),report().replace('FDAGENTS_DRC_ERRORS:0\n',''),report(certified=35),report()+report()]:
            bad,_=await self.check(text)
            self.assertFalse(bad['measurement_complete'])
            self.assertIsNot(bad['placed_legal'],True)
        bad,_=await self.check(report(raw=37,physical=1))
        self.assertFalse(bad['placed_legal'])

    def test_profile_requires_native_context(self):
        for key in ['PACT_VIVADO_BACKEND','PACT_VSESSION_PROFILE','PACT_VIVADO_ONLY']:
            with patch.dict(os.environ,{'PACT_PLACEMENT_GATE':'non-macro','PACT_VIVADO_BACKEND':'vsession','PACT_VSESSION_PROFILE':'optimizer-native','PACT_VIVADO_ONLY':'1',key:'wrong'}):
                with self.assertRaises(ValueError):m._placement_gate()
        with patch.dict(os.environ, {'PACT_PLACEMENT_GATE': 'typo'}):
            with self.assertRaises(ValueError):m._placement_gate()

    def test_tcl_census_literal_descendants_and_missing_evidence(self):
        helper=Path(m.__file__).resolve().parents[1]/'VivadoMCP/placement_profile.tcl'
        fixture=r'''
source $::env(HELPER)
set raw {io[0] io\x}
set cells [dict create]
foreach parent $raw {
 dict set cells $parent [dict create NAME $parent PRIMITIVE_LEVEL MACRO IS_PRIMITIVE 1 STATUS UNPLACED LOC {} BEL {}]
 set child "$parent/leaf"
 dict set cells $child [dict create NAME $child PRIMITIVE_LEVEL INTERNAL IS_PRIMITIVE 0 STATUS PLACED LOC SITE BEL BUF]
}
dict set cells {io[0]evil/leaf} [dict create NAME {io[0]evil/leaf} PRIMITIVE_LEVEL LEAF STATUS PLACED LOC SITE BEL BUF]
proc get_property {key cell} {global cells;return [dict get $cells $cell $key]}
proc get_cells {args} {
 global raw cells mode
 if {[lindex [lindex $args end] 0] ne "NAME"} {return $raw}
 if {$mode eq "empty"} {return {}}
 if {$mode eq "foreign"} {return {{io[0]evil/leaf}}}
 if {$mode eq "error"} {error {query unavailable}}
 set result {};foreach cell [dict keys $cells] {if {[string match [lindex [lindex $args end] 2] $cell]} {lappend result $cell}}
 return $result
}
set mode good
if {[dict get [pact_placement_report] certified_macros]!=2} {error {escaped name census failed}}
set mode empty
if {[dict get [pact_placement_report] blocking_unplaced]!=2} {error {empty descendants exempted}}
set mode foreign
if {[dict get [pact_placement_report] blocking_unplaced]!=2} {error {foreign prefix exempted}}
set mode error
if {[dict get [pact_placement_report] blocking_unplaced]!=2} {error {query failure exempted}}
set mode good
dict set cells {io[0]/leaf} STATUS UNPLACED
if {[dict get [pact_placement_report] blocking_unplaced]!=1} {error {unplaced descendant exempted}}
dict set cells {io[0]/leaf} STATUS PLACED
dict set cells {io[0]/leaf} BEL {}
if {[dict get [pact_placement_report] blocking_unplaced]!=1} {error {missing BEL exempted}}
dict set cells {io[0]/leaf} BEL BUF
dict set cells {io[0]/leaf} PRIMITIVE_LEVEL UNKNOWN
if {[dict get [pact_placement_report] blocking_unplaced]!=1} {error {unknown level exempted}}
dict set cells {io[0]/leaf} PRIMITIVE_LEVEL INTERNAL
dict set cells {io[0]} NAME {}
if {[dict get [pact_placement_report] blocking_unplaced]!=1} {error {missing macro NAME exempted}}
puts FIXTURE_OK
'''
        result=subprocess.run(['tclsh'],input=fixture,text=True,capture_output=True,env={**os.environ,'HELPER':str(helper)},timeout=5)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stderr,'')
        self.assertIn('FIXTURE_OK',result.stdout)
