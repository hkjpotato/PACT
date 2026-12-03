"""Offline no-helper binding tests, no JVM or EDA execution."""
import json,os,tempfile,unittest,sys,types
from pathlib import Path
from unittest.mock import Mock,patch
from RapidWrightMCP import checkpoint_binding as b

class BindingTests(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.p=Path(self.t.name)
  self.d=self.p/'input.dcp';self.d.write_bytes(b'offline fixture')
  self.e=self.p/'input.edf';self.e.write_bytes(b'(edif offline_fixture)')
  self.m=self.p/'binding.json';self.m.write_text(json.dumps({'dcpSha256':b.sha256(self.d),
    'edifPath':str(self.e),'edifSha256':b.sha256(self.e)}))
  self.env=patch.dict(os.environ,{'PACT_RW_NO_VIVADO':'1','PACT_RW_BINDING':str(self.m)})
  self.env.start();self.addCleanup(self.env.stop)
  self.guard=patch('VivadoMCP.session_transport.verify');self.guard.start();self.addCleanup(self.guard.stop)
  self.Design=Mock()
 def test_exact_binding_uses_two_argument_load_and_disables_helper(self):
  b.read_design(self.Design,self.d)
  self.Design.setAutoGenerateReadableEdif.assert_called_once_with(False)
  self.Design.readCheckpoint.assert_called_once_with(str(self.d),str(self.e.resolve()))
 def test_foreign_checkpoint_refuses_before_load(self):
  self.d.write_bytes(b'other')
  with self.assertRaisesRegex(RuntimeError,'exact checkpoint'):b.read_design(self.Design,self.d)
  self.Design.readCheckpoint.assert_not_called()
 def test_changed_edif_refuses_before_load(self):
  self.e.write_bytes(b'changed')
  with self.assertRaisesRegex(RuntimeError,'changed'):b.read_design(self.Design,self.d)
  self.Design.readCheckpoint.assert_not_called()
 def test_preexisting_unowned_jvm_is_rejected(self):
  jar=self.p/'runtime.jar';jar.write_bytes(b'fake jar')
  m=json.loads(self.m.read_text());m.update(jarPath=str(jar),jarSha256=b.sha256(jar))
  self.m.write_text(json.dumps(m))
  jp=types.ModuleType('jpype');jp.__path__=[];jp.isJVMStarted=lambda:True
  imports=types.ModuleType('jpype.imports')
  with patch.dict(sys.modules,{'jpype':jp,'jpype.imports':imports}), \
       patch.dict(os.environ,{'PACT_RW_JVM':'/fixture/libjvm.so'}), \
       patch.object(b,'_runtime_identity',None):
   with self.assertRaisesRegex(RuntimeError,'Unowned'):b.initialize_bound_runtime()

if __name__=='__main__':unittest.main()
