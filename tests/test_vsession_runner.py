"""Offline runner ordering/restoration tests; all tool execution is mocked."""
import asyncio
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from VivadoMCP import session_transport as st

path=Path(__file__).resolve().parents[1]/'experiments/vsession/run_native_skill.py'
spec=importlib.util.spec_from_file_location('pact_session_runner',path)
runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)

class RunnerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.source=self.root/'original.dcp'
        self.source.write_bytes(b'OFFLINE FIXTURE');self.calls=[]
        async def call(name,args,**kw):
            self.calls.append((name,args,kw))
            return '6.0' if 'PERIOD' in args.get('command','') else 'OFFLINE REPORT'
        self.mcp=SimpleNamespace(start_servers=AsyncMock(),get_wns=AsyncMock(return_value=.161),
            call_vivado=call,vivado_session=object(),cleanup=AsyncMock())
        self.client=patch('FDAgents.mcp_client.MCPClient',return_value=self.mcp)
        self.client.start();self.addCleanup(self.client.stop)

    async def test_first_action_loads_source_and_known_failure_restores(self):
        with patch('FDAgents.skills.critical_net_reroute.CriticalNetRerouteSkill.execute',
                   new_callable=AsyncMock,side_effect=ValueError('known refusal')), \
             patch.object(st,'require_known_outcome'):
            code=await runner.execute(self.source,self.root,'i_clk')
        self.assertEqual(code,1)
        self.assertEqual(self.calls[0][0],'open_checkpoint')
        self.assertEqual(self.calls[0][1]['dcp_path'],str(self.source))
        self.assertEqual(self.calls[-1][0],'open_checkpoint')
        self.assertEqual(self.calls[-1][2]['timeout'],runner.RESTORE_SECONDS)
        self.assertTrue(json.loads((self.root/'result.json').read_text())['restored'])

    async def test_unknown_state_does_not_attempt_rollback(self):
        with patch('FDAgents.skills.critical_net_reroute.CriticalNetRerouteSkill.execute',
                   new_callable=AsyncMock,side_effect=ValueError('unknown failure')), \
             patch.object(st,'require_known_outcome',side_effect=RuntimeError('uncertain')):
            code=await runner.execute(self.source,self.root,'i_clk')
        self.assertEqual(code,1)
        self.assertEqual(sum(n=='open_checkpoint' for n,_,_ in self.calls),1)
        r=json.loads((self.root/'result.json').read_text())
        self.assertFalse(r['restored']);self.assertIn('uncertain',r['restoreError'])

if __name__=='__main__':unittest.main()
