"""Offline safety/control tests. No Vivado, DCP, network or real Slurm calls."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from VivadoMCP import session_transport as st
from VivadoMCP import vivado_mcp_server as server


class TransportTests(unittest.TestCase):
    def setUp(self):
        st._uncertain = False
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.script = self.root / 'tools/vivado_session/vsession.py'
        self.script.parent.mkdir(parents=True)
        self.script.touch()
        self.session = self.root / 'session'
        self.session.mkdir()
        (self.session / 'meta.json').write_text(json.dumps({
            'job': '123', 'harness': str(self.script.parent),
            'resources': {'partition': 'reviewed', 'cpus': 4, 'memGiB': 48, 'hours': 3},
        }))
        # Unit-test fixture only; no executable or scontrol is invoked.
        self.env = patch.dict(os.environ, {
            'PACT_VIVADO_BACKEND': 'vsession', 'SLURM_JOB_ID': '123',
            'PACT_VSESSION_SCRIPT': str(self.script), 'PACT_VSESSION_DIR': str(self.session),
        })
        self.env.start(); self.addCleanup(self.env.stop)
        self.guard = SimpleNamespace(observe=Mock(return_value={
            'jobId': '123', 'job': {'TimeLimit': '03:00:00'},
        }), validate_observation=Mock(), remaining_seconds=Mock(return_value=10800))
        self.bridge = SimpleNamespace(refuse=Mock(return_value=None),
            run_recorded=Mock(return_value=(1, {'status': 'ok', 'code': 0}, 'value\n')))
        self.loader = patch.object(st, '_load', side_effect=lambda p:
            self.guard if p.endswith('slurm_job.py') else self.bridge)
        self.loader.start(); self.addCleanup(self.loader.stop)

    def test_attaches_and_records_without_starting_process(self):
        with patch.object(server.pexpect, 'spawn') as spawn:
            self.assertEqual(server.run_tcl_command('version -short', 30), 'value')
        spawn.assert_not_called()
        self.assertEqual(self.bridge.run_recorded.call_count, 1)
        req, obs = self.guard.validate_observation.call_args.args
        self.assertEqual(req['resources'], {'partition':'reviewed','cpus':4,
            'memoryMiB':49152,'workloadSeconds':30})
        self.assertEqual(obs['jobId'], '123')

    def test_missing_allocation_refuses_before_bridge(self):
        with patch.dict(os.environ, {'SLURM_JOB_ID': ''}):
            with self.assertRaisesRegex(RuntimeError, 'No real SLURM_JOB_ID'):
                st.run('report_timing')
        self.bridge.run_recorded.assert_not_called()
        self.guard.observe.assert_not_called()

    def test_all_guard_failures_propagate_without_connection(self):
        for reason in ['login node', 'wrong node', 'wrong owner', 'expired', 'insufficient memory']:
            self.guard.validate_observation.side_effect = ValueError(reason)
            with self.assertRaisesRegex(ValueError, reason): st.run('report_timing')
        self.bridge.run_recorded.assert_not_called()

    def test_wrong_session_job_refuses(self):
        self.guard.observe.return_value['jobId'] = '456'
        with self.assertRaisesRegex(RuntimeError, 'allocation differ'): st.run('report_timing')
        self.bridge.run_recorded.assert_not_called()

    def test_unknown_outcome_blocks_next_command_without_replay(self):
        for status in ['client-timeout', 'transport-error', 'busy']:
            st._uncertain = False
            (self.session/'pact-uncertain.json').unlink(missing_ok=True)
            (self.session/'pact-inflight.json').unlink(missing_ok=True)
            self.bridge.run_recorded.reset_mock()
            self.bridge.run_recorded.return_value = (1, {'status':status,'code':None}, '')
            with self.assertRaises(RuntimeError): st.run('route_design')
            with self.assertRaisesRegex(RuntimeError, 'outcome uncertain'): st.run('version')
            self.assertEqual(self.bridge.run_recorded.call_count, 1)

    def test_uncertainty_survives_module_state_reset(self):
        st.mark_uncertain('timeout fixture')
        st._uncertain = False
        with self.assertRaisesRegex(RuntimeError, 'outcome uncertain'): st.run('version')
        self.bridge.run_recorded.assert_not_called()

    def test_known_tcl_error_does_not_trigger_replay_or_unknown_latch(self):
        self.bridge.run_recorded.return_value = (1, {'status':'tcl-error','code':1}, 'bad Tcl')
        with self.assertRaisesRegex(RuntimeError, 'tcl-error'): st.run('broken')
        self.assertFalse(st._uncertain)
        self.assertEqual(self.bridge.run_recorded.call_count, 1)

    def test_stale_inflight_crash_marker_blocks_a_new_client(self):
        (self.session/'pact-inflight.json').write_text('{"pid":1}')
        with self.assertRaisesRegex(RuntimeError, 'outcome uncertain'): st.run('version')
        self.bridge.run_recorded.assert_not_called()

    def test_start_and_restart_cannot_touch_external_process(self):
        with patch.object(server, 'cleanup_vivado') as cleanup, patch.object(server.pexpect, 'spawn') as spawn:
            with self.assertRaisesRegex(RuntimeError, 'cannot start'): server.start_vivado()
            with self.assertRaisesRegex(RuntimeError, 'externally owned'): server.restart_vivado_process()
        cleanup.assert_not_called(); spawn.assert_not_called()

    def test_multiline_script_is_one_atomic_bridge_call(self):
        script = 'puts {first}\n' + 'set value {long script}\n' * 250
        self.assertEqual(server.run_tcl_script(script), 'value')
        self.assertEqual(self.bridge.run_recorded.call_count, 1)
        self.assertEqual(self.bridge.run_recorded.call_args.args[1], script)

    def test_unknown_backend_refuses_instead_of_owned_fallback(self):
        with patch.dict(os.environ, {'PACT_VIVADO_BACKEND': 'typo'}):
            with self.assertRaisesRegex(RuntimeError, 'Unknown'): server.run_tcl_command('version')


if __name__ == '__main__': unittest.main()
