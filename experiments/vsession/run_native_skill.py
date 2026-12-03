#!/usr/bin/env python3
"""One upstream Vivado-only skill on an already verified, exclusive warm session."""
import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from pathlib import Path
import sys
import time

TRIAL_SECONDS = 720
RESTORE_SECONDS = 120
CLEANUP_SECONDS = 60
TOTAL_SECONDS = TRIAL_SECONDS + RESTORE_SECONDS + CLEANUP_SECONDS

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from VivadoMCP import session_transport


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(4 << 20), b''): h.update(block)
    return h.hexdigest()


async def execute(source, out, clock, mode="native"):
    # Import PACT only after the entrypoint's real allocation check.
    from FDAgents.mcp_client import MCPClient
    from FDAgents.skills.critical_net_reroute import CriticalNetRerouteSkill
    from FDAgents.skills.selective_branch_reroute import SelectiveBranchRerouteSkill
    mcp = MCPClient(out)
    mcp.target_clock = clock
    record = {'status':'started', 'execution':'native-pending', 'inputSha256':digest(source),
              'input':str(source), 'profile':'upstream critical_net_reroute, bounded to one candidate',
              'params':{'selection_mode':'window','max_candidates':1,'max_fanout':80,
                        'route_mode':'delay_group','route_timeout_s':300},
              'promoted':False, 'restored':False}
    if mode == 'cooperative':
        record.update(profile='upstream selective_branch_reroute, one branch/candidate',
            params={'max_branches':1,'max_candidates':1,'num_paths':8,
                    'min_detour_ratio':1.3,'_contest_clock':clock,'route_timeout_s':300})
    start = time.monotonic()
    code = 1
    async def trial():
        await mcp.start_servers()
        await mcp.call_vivado('open_checkpoint', {'dcp_path':str(source), 'timeout':120}, timeout=120)
        before = await mcp.get_wns(clock, allow_fallback=False)
        if before is None: raise RuntimeError('Baseline clock WNS unavailable')
        period_text = await mcp.call_vivado('run_tcl', {
            'command':f'get_property PERIOD [get_clocks {{{clock}}}]'}, timeout=60)
        period = float(period_text.strip())
        if period <= 0: raise RuntimeError('Invalid native clock period')
        record.update(baselineWns=before, clock=clock, clockPeriodNs=period)
        for label, cmd in [('baseline-timing','report_timing_summary -check_timing_verbose -return_string'),
                           ('baseline-route','report_route_status -return_string')]:
            text = await mcp.call_vivado('run_tcl', {'command':cmd}, timeout=360)
            (out / (label+'.rpt')).write_text(text)
        params = dict(record['params'], input_dcp=str(source), _candidate_output_cap=1,
                      _execution_deadline_monotonic=time.monotonic()+600,
                      _candidate_commit_reserve_s=60)
        skill = CriticalNetRerouteSkill() if mode == 'native' else SelectiveBranchRerouteSkill()
        target = 'critical' if mode == 'native' else 'auto_high_detour'
        result = await asyncio.wait_for(skill.execute(
            mcp, target=target, params=params, before_wns=before, clock_period=period), 600)
        record.update(status='skill-returned', skill=asdict(result),
                      execution='real-native-skill', fullAcceptance='not-performed')
        # Upstream skill legality is routing-only. Keep candidates provisional.
        text = await mcp.call_vivado('run_tcl', {
            'command':'report_timing_summary -check_timing_verbose -return_string'}, timeout=360)
        (out/'returned-state-timing.rpt').write_text(text)
        text = await mcp.call_vivado('run_tcl', {'command':'report_drc -return_string'}, timeout=360)
        (out/'returned-state-drc.rpt').write_text(text)
        return 0 if result.success else 2
    try:
        code = await asyncio.wait_for(trial(), TRIAL_SECONDS)
    except Exception as exc:
        record.update(status='failed', error=str(exc))
    finally:
        try:
            session_transport.require_known_outcome()
            if mcp.vivado_session is not None:
                await mcp.call_vivado('open_checkpoint', {'dcp_path':str(source), 'timeout':RESTORE_SECONDS}, timeout=RESTORE_SECONDS)
                record['restored'] = True
        except Exception as exc:
            record['restoreError'] = str(exc)
            code = 1
        try: await asyncio.wait_for(mcp.cleanup(), CLEANUP_SECONDS)
        except Exception as exc:
            record['cleanupError'] = str(exc);code = 1
        record.update(elapsedSeconds=time.monotonic()-start,
                      originalFileUnchanged=digest(source)==record['inputSha256'])
        if not record['originalFileUnchanged']: code = 1
        (out/'result.json').write_text(json.dumps(record, indent=2, default=str)+'\n')
    return code


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dcp', required=True, type=Path)
    p.add_argument('--clock', required=True)
    p.add_argument('--mode', choices=['native','cooperative'], default='native')
    args = p.parse_args()
    if os.environ.get('PACT_VIVADO_BACKEND') != 'vsession':
        p.error('Explicit vsession mode required; no owned-process fallback')
    if args.mode == 'native' and os.environ.get('PACT_VIVADO_ONLY') != '1':
        p.error('Native control requires PACT_VIVADO_ONLY=1')
    if args.mode == 'cooperative' and (os.environ.get('PACT_VIVADO_ONLY') != '0' or
                                      os.environ.get('PACT_RW_NO_VIVADO') != '1'):
        p.error('Cooperation requires explicit RW enable and no-helper mode')
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_/.-]*', args.clock):
        p.error('A plain explicit clock name is required')
    _, session = session_transport.verify(TOTAL_SECONDS)
    source = args.dcp.resolve(strict=True)
    meta = json.loads((session/'meta.json').read_text())
    if source != Path(meta['dcp']).resolve(strict=True):
        p.error('Use the existing session baseline, not an unrelated checkpoint')
    launch = json.loads((session/'allocation.json').read_text())
    if digest(source) != launch['dcpSha256']:
        p.error('Baseline differs from the checkpoint verified at session launch')
    out = session / (('pact-native-' if args.mode == 'native' else 'pact-cooperative-')+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    out.mkdir(mode=0o700)
    return asyncio.run(execute(source, out, args.clock, args.mode))


if __name__ == '__main__': raise SystemExit(main())
