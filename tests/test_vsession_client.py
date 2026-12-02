"""Offline client and upstream-skill lifecycle; mocked tools produce no FPGA evidence."""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from VivadoMCP import session_transport as st
from VivadoMCP import vivado_mcp_server as server
from FDAgents.mcp_client import MCPClient
from FDAgents.skills.critical_net_reroute import CriticalNetRerouteSkill


class ClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env=patch.dict(os.environ, {'PACT_VIVADO_BACKEND':'vsession',
            'PACT_VIVADO_ONLY':'1','PACT_VSESSION_DIR':str(self.root)})
        self.env.start();self.addCleanup(self.env.stop);st._uncertain=False
        self.addCleanup(setattr,st,'_uncertain',False)

    async def test_native_only_never_starts_rw(self):
        client=MCPClient(self.root,debug=True)
        with patch.object(client,'_start_vivado_server',new_callable=AsyncMock) as vivado, \
             patch('FDAgents.mcp_client.stdio_client',side_effect=AssertionError('RW started')):
            await client.start_servers()
        vivado.assert_awaited_once()
        with self.assertRaisesRegex(RuntimeError,'disabled'):
            await client._call_rw_unlocked('initialize_rapidwright',{},1)

    async def test_restart_and_reconnect_refused(self):
        client=MCPClient(self.root)
        with self.assertRaisesRegex(RuntimeError,'cannot be restarted'):await client.restart_vivado()
        with self.assertRaisesRegex(RuntimeError,'reconciliation'):await client._reconnect_vivado_server()

    async def test_client_timeout_and_cancel_persist_unknown_state(self):
        for exc in [asyncio.TimeoutError(),asyncio.CancelledError()]:
            st._uncertain=False;(self.root/'pact-uncertain.json').unlink(missing_ok=True)
            client=MCPClient(self.root)
            client.vivado_session=type('FakeSession',(),{'call_tool':AsyncMock(side_effect=exc)})()
            with self.assertRaises(type(exc)):
                await client._call_vivado_unlocked('run_tcl',{'command':'test'},1)
            self.assertTrue((self.root/'pact-uncertain.json').exists())
            st._uncertain=False
            with self.assertRaisesRegex(RuntimeError,'outcome uncertain'):
                await client._call_vivado_unlocked('run_tcl',{'command':'next'},1)
            self.assertEqual(client.vivado_session.call_tool.await_count,1)

    async def test_isolated_worker_tool_rejected_before_dispatch(self):
        with patch.object(server,'run_tcl_command',side_effect=AssertionError('dispatch')):
            response=await server.call_tool('apply_registered_closure_worker',{})
        self.assertIn('disabled',response[0].text)

    async def test_runner_refuses_before_reading_input_without_allocation(self):
        env=dict(os.environ);env.pop('SLURM_JOB_ID',None)
        script=Path(__file__).resolve().parents[1]/'experiments/vsession/run_native_skill.py'
        result=subprocess.run([sys.executable,str(script),'--dcp','/does-not-exist.dcp',
            '--clock','i_clk'],env=env,capture_output=True,text=True,timeout=10)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('No real SLURM_JOB_ID',result.stderr)
        self.assertNotIn('FileNotFoundError',result.stderr)

    async def test_real_upstream_skill_with_mock_tools(self):
        root=self.root;calls=[]
        class Tools:
            run_dir=root
            target_clock='i_clk'
            async def get_wns(self,*a,**kw):return .2
            async def call_vivado(self,name,args,**kw):
                calls.append((name,args))
                if name=='extract_critical_path_pins':
                    Path(args['output_file']).write_text(json.dumps([['src/Q','lut/I0','lut/O','dst/D']]))
                if name=='run_tcl' and 'FDAGENTS_DISCOVER' in args['command']:
                    return 'FDAGENTS_NETS datapath/signal'
                if name=='report_route_status':
                    return '# of routable nets : 1\n# of fully routed nets : 1\n# of nets with routing errors : 0\n# of unrouted nets : 0\n'
                if name=='write_checkpoint':Path(args['dcp_path']).write_bytes(b'OFFLINE TEST PLACEHOLDER')
                return ''
        source=root/'source.dcp';source.write_bytes(b'OFFLINE TEST INPUT')
        result=await CriticalNetRerouteSkill().execute(Tools(),'critical',
            {'input_dcp':str(source),'max_candidates':1},.1,6.)
        self.assertTrue(result.success,result.summary)
        self.assertEqual(source.read_bytes(),b'OFFLINE TEST INPUT')
        scripts=[a['command'] for n,a in calls if n=='run_tcl']
        self.assertTrue(any('route_design -unroute -nets' in x and 'route_design -nets $nets -delay' in x for x in scripts))
        self.assertEqual(sum(n=='write_checkpoint' for n,_ in calls),1)


if __name__=='__main__':unittest.main()
