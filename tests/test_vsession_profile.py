"""Offline capability/dispatch checks; no agent, Vivado, worker or farm execution."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from FDAgents.mcp_client import MCPClient
from FDAgents.skills.phys_opt import PhysOptSkill
from VivadoMCP import session_transport as st
from VivadoMCP import vivado_mcp_server as server


class ProfileTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {
            'PACT_VIVADO_BACKEND': 'vsession', 'PACT_VIVADO_ONLY': '1',
            'PACT_VSESSION_PROFILE': 'bounded-skill',
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    async def test_default_preserves_seven_tools_and_blocks_new_mutation(self):
        os.environ.pop('PACT_VSESSION_PROFILE')
        self.assertEqual(len(st.allowed_tools()), 7)
        self.assertEqual({t.name for t in await server.list_tools()}, st.BOUNDED_SKILL_TOOLS)
        with patch.object(server, 'run_tcl_command') as tcl:
            for name in st.OPTIMIZER_NATIVE_TOOLS - st.BOUNDED_SKILL_TOOLS:
                response = await server.call_tool(name, {})
                self.assertIn('disabled', response[0].text)
        tcl.assert_not_called()

    async def test_explicit_native_profile_advertises_only_eleven_tools(self):
        os.environ['PACT_VSESSION_PROFILE'] = 'optimizer-native'
        expected = st.BOUNDED_SKILL_TOOLS | {
            'get_critical_high_fanout_nets', 'report_timing_path_profile',
            'extract_critical_path_cells', 'phys_opt_design',
        }
        self.assertEqual(st.allowed_tools(), expected)
        self.assertEqual({t.name for t in await server.list_tools()}, expected)

    async def test_native_physopt_uses_original_tcl_handler_and_flags(self):
        os.environ['PACT_VSESSION_PROFILE'] = 'optimizer-native'
        with patch.object(server, 'run_tcl_command', return_value='native output') as tcl, \
             patch.object(server.pexpect, 'spawn') as spawn:
            response = await server.call_tool('phys_opt_design', {
                'routing_opt': True, 'critical_pin_opt': True, 'timeout': 17,
            })
        tcl.assert_called_once_with('phys_opt_design -routing_opt -critical_pin_opt', timeout=17)
        self.assertIn('native output', response[0].text)
        spawn.assert_not_called()

    async def test_native_collection_dispatches_existing_helpers(self):
        os.environ['PACT_VSESSION_PROFILE'] = 'optimizer-native'
        calls = [
            ('get_critical_high_fanout_nets', {}, (50, 100, True, 600, None)),
            ('report_timing_path_profile', {}, (50, 600, None)),
            ('extract_critical_path_cells', {}, (50, None, 600, None)),
        ]
        for name, arguments, expected in calls:
            with self.subTest(tool=name), patch.object(server, name, return_value='real-helper-result') as helper:
                response = await server.call_tool(name, arguments)
                helper.assert_called_once_with(*expected)
                self.assertEqual(response[0].text, 'real-helper-result')

    async def test_native_does_not_enable_workers_or_lifecycle(self):
        os.environ['PACT_VSESSION_PROFILE'] = 'optimizer-native'
        with patch.object(server, 'run_tcl_command') as tcl, \
             patch.object(server, 'restart_vivado_process') as restart:
            for name in ('restart_vivado', 'apply_registered_closure_worker',
                         'synthesize_registered_product_modules', 'route_registered_product_bundle',
                         'write_verilog_simulation', 'analyze_carry_clouds'):
                response = await server.call_tool(name, {})
                self.assertIn('disabled', response[0].text)
        tcl.assert_not_called()
        restart.assert_not_called()

    async def test_unknown_profile_fails_without_dispatch_or_capability_fallback(self):
        os.environ['PACT_VSESSION_PROFILE'] = 'optimizer-nativ'
        with self.assertRaisesRegex(RuntimeError, 'Unknown PACT_VSESSION_PROFILE'):
            await server.list_tools()
        with patch.object(server, 'run_tcl_command') as tcl:
            response = await server.call_tool('run_tcl', {'command': 'version'})
        self.assertIn('Unknown PACT_VSESSION_PROFILE', response[0].text)
        tcl.assert_not_called()

    async def test_native_requires_rw_off_before_either_mcp_child_starts(self):
        os.environ['PACT_VSESSION_PROFILE'] = 'optimizer-native'
        os.environ['PACT_VIVADO_ONLY'] = '0'
        with tempfile.TemporaryDirectory() as directory:
            client = MCPClient(Path(directory), debug=True)
            with patch.object(client, '_start_vivado_server', new_callable=AsyncMock) as vivado, \
                 patch('FDAgents.mcp_client.stdio_client') as stdio:
                with self.assertRaisesRegex(RuntimeError, 'PACT_VIVADO_ONLY=1'):
                    await client.start_servers()
        vivado.assert_not_awaited()
        stdio.assert_not_called()

    async def test_profile_failure_precedes_workbench_guard_or_bridge(self):
        os.environ['PACT_VSESSION_PROFILE'] = 'unknown'
        with patch.object(st, '_load') as load:
            with self.assertRaisesRegex(RuntimeError, 'Unknown PACT_VSESSION_PROFILE'):
                st.verify()
        load.assert_not_called()

    async def test_owned_backend_tool_surface_unchanged(self):
        os.environ['PACT_VIVADO_BACKEND'] = 'owned'
        os.environ['PACT_VSESSION_PROFILE'] = 'unknown'
        names = {t.name for t in await server.list_tools()}
        self.assertIn('restart_vivado', names)
        self.assertIn('synthesize_registered_product_modules', names)

    async def test_native_tools_all_declare_numeric_timeout(self):
        os.environ['PACT_VSESSION_PROFILE'] = 'optimizer-native'
        for tool in await server.list_tools():
            self.assertEqual(tool.inputSchema['properties']['timeout']['type'], 'number')

    async def test_native_rpc_gets_inner_timeout_without_mutating_arguments(self):
        os.environ['PACT_VSESSION_PROFILE'] = 'optimizer-native'
        with tempfile.TemporaryDirectory() as directory:
            client = MCPClient(Path(directory), debug=True)
            rpc = AsyncMock(return_value=SimpleNamespace(
                content=[SimpleNamespace(type='text', text='ok')], isError=False))
            client.vivado_session = SimpleNamespace(call_tool=rpc)
            for supplied, expected in [({}, 4790), ({'timeout': 20}, 20), ({'timeout': 9000}, 4790)]:
                params = {'directive': 'Explore', **supplied}
                with patch.object(st, 'require_known_outcome'):
                    await client._call_vivado_unlocked('phys_opt_design', params, 4800)
                rpc.assert_awaited_once_with('phys_opt_design', {'directive': 'Explore', 'timeout': expected})
                self.assertEqual(params, {'directive': 'Explore', **supplied})
                self.assertIsNot(rpc.call_args.args[1], params)
                rpc.reset_mock()

    async def test_upstream_physopt_timing_fallback_needs_no_other_tools(self):
        os.environ['PACT_VSESSION_PROFILE'] = 'optimizer-native'
        calls = []
        with tempfile.TemporaryDirectory() as directory:
            class Tools:
                run_dir = Path(directory)

                async def get_wns(self):
                    return None  # Exercise the original timing-summary fallback.

                async def call_vivado(self, name, arguments, **kwargs):
                    self_check = name in st.allowed_tools()
                    if not self_check:
                        raise AssertionError('Unexpected capability: ' + name)
                    calls.append(name)
                    if name == 'report_route_status':
                        return '# of routable nets : 1\n# of fully routed nets : 1\n# of nets with routing errors : 0\n# of unrouted nets : 0\n'
                    if name == 'write_checkpoint':
                        Path(arguments['dcp_path']).write_bytes(b'OFFLINE PLACEHOLDER')
                    return 'offline mocked output'

            with patch('FDAgents.skills.phys_opt.parse_timing_summary_static', return_value={'wns': .2}):
                result = await PhysOptSkill().execute(Tools(), 'Explore', {}, .1, 6.)
        self.assertTrue(result.success, result.summary)
        self.assertEqual(calls, ['phys_opt_design', 'report_timing_summary', 'report_route_status', 'write_checkpoint'])

    async def test_explicit_native_timeout_is_preserved_or_capped_inside_outer(self):
        os.environ['PACT_VSESSION_PROFILE'] = 'optimizer-native'
        for explicit, expected in [(20, 20), (9000, 90)]:
            params = {'timeout': explicit}
            result = st.tool_arguments('phys_opt_design', params, 100)
            self.assertEqual(result['timeout'], expected)
            self.assertLess(result['timeout'], 100)
            self.assertEqual(params, {'timeout': explicit})
        self.assertEqual(st.tool_arguments('run_tcl', {}, .5)['timeout'], .25)

    async def test_invalid_native_budgets_refuse_before_rpc(self):
        os.environ['PACT_VSESSION_PROFILE'] = 'optimizer-native'
        for value in [0, -1, float('inf'), float('nan'), True]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                st.tool_arguments('phys_opt_design', {}, value)
            with self.subTest(explicit=value), self.assertRaises(ValueError):
                st.tool_arguments('phys_opt_design', {'timeout': value}, 100)

    async def test_bounded_and_owned_keep_original_timeout_behavior(self):
        arguments = {'directive': 'Explore'}
        self.assertIs(st.tool_arguments('run_tcl', arguments, 100), arguments)
        os.environ['PACT_VIVADO_BACKEND'] = 'owned'
        os.environ['PACT_VSESSION_PROFILE'] = 'optimizer-native'
        self.assertIs(st.tool_arguments('phys_opt_design', arguments, 100), arguments)


if __name__ == '__main__':
    unittest.main()
