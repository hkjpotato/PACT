# PACT on an existing Slurm Vivado session

Base: upstream PACT `40810620b70bfa073da6b292d37683b34f764fbf`.

Reuse PACT's `critical_net_reroute` skill and Vivado MCP tools. Replace only the transport that would otherwise start Vivado. The existing external workbench remains responsible for allocation, licence checks, the Tcl bridge and its deadline.

```text
PACT skill → existing Vivado MCP → workbench run_recorded → warm Tcl bridge
                                                              ↓
                                                   Vivado in verified Slurm
```

The first experiment is a bounded invocation of the upstream Vivado-only skill, not a reproduction of PACT's complete agent policy or published benchmark results. It uses the native report-based selector before adding RW evidence.

## State

- Fork and upstream identity recorded.
- Existing-session transport and Vivado-only MCP selection implemented.
- 19 local control/safety tests pass, including the actual upstream skill with mocked tools.
- Two private native trials completed: the default native selector found no applicable target; the cooperative branch skill generated a provisional candidate and returned it to native measurement. Full agent/policy execution has **not** been performed.
- No FPGA result is implied by an offline test.

## Runtime contract

Run the PACT process in the same verified allocation/node as the existing session. Provide the external `tools/vivado_session/vsession.py` path and session directory. No workbench source is copied into this fork. The adapter reuses its allocation guard and recorded-command function. It neither allocates resources nor starts/releases Vivado.

Select `PACT_VIVADO_BACKEND=vsession` explicitly. Missing/expired/wrong-node session, command errors or observation failures must fail closed. On a command timeout, stop submitting and inspect the existing session; never replay automatically or restart it. Keep this research session exclusive during a trial because the loaded design is mutable shared state.

Private baseline identities, paths and native results belong in the private experiment workbench, not this public fork.

## Running after network access returns

Use the existing workbench to obtain one reviewed allocation/session. Do not launch this from a login shell. Run the following process with `srun --overlap --exact --jobid=...` on that session's allocated node; set CPU/thread limits consistent with the allocation. Confirm no other client is changing the design during this trial.

```bash
export PACT_VIVADO_BACKEND=vsession
export PACT_VIVADO_ONLY=1
export PACT_VSESSION_SCRIPT=/path/to/staged/tools/vivado_session/vsession.py
export PACT_VSESSION_DIR=/path/to/existing/session
/path/to/pact/python experiments/vsession/run_native_skill.py \
  --dcp /path/to/the/session/original.dcp --clock i_clk
```

The runner checks allocation before importing the agent or reading a DCP, verifies the original against the session-launch identity, and explicitly loads it before baseline measurement. It permits one candidate / a 600 s skill budget inside a 720 s trial, with 120 s reserved for restoration and 60 s for MCP cleanup (900 s overall orchestration budget). The Slurm guard requires another 60 s reserve and the actual allocation hard deadline remains authoritative. It calls the unchanged upstream `CriticalNetRerouteSkill` with its default window selector, fanout cap 80 and `delay_group` route mode. No LLM or RW backend is started. Candidate output and reports remain in a private subfolder of the external session. The original is restored only when the command outcome is known; session lifetime stays with the external owner.

This is a whole-net trial with upstream `-preserve -tns_cleanup` and a fallback if delay routing fails. It is not the same action as a single physical-branch reroute. Keep requested commands and actual fallback output. The skill's routing-legal result remains provisional; complete timing, functional and constraint acceptance is a separate gate.

A durable `pact-inflight.json` is written before submission and cleared only on an authoritative success/Tcl-error response; a process crash therefore leaves a reconciliation gate. Unknown bridge/client timeout, cancellation or transport error creates `pact-uncertain.json` in the external session. It blocks fresh MCP processes too. Inspect the backend with the existing workbench, reconcile the in-flight command and design state, then explicitly clear that marker; no automatic retry, restart or rollback is performed under uncertainty. Closing the MCP transport does not kill the external Vivado.

The default `bounded-skill` attach profile enables only the seven tools used by this bounded native skill. This is trusted generated Tcl, not a sandbox for arbitrary scripts. Other PACT tools, including isolated Vivado workers, are disabled in this profile.

## Offline checks

```bash
python -m unittest discover -s tests -p 'test_vsession*.py' -v
```

The 19 tests ran on local CPython 3.13.15 with MCP 1.28.1; upstream's complete artifact specifies 3.13.14. The bounded skills also ran on a guarded Linux node with CPython 3.13.18 and Vivado 2026.1.1; that does not qualify the complete agent or the reference 2025.1 environment. Mock timing values are test fixtures, never native experiment labels. The 19 tests themselves are offline; later native trials are separate evidence.

## Where RW could be added later

First retain the native-only action and result as the control. Then test one declared additional RW feature/policy against the same input, action budget and native labels. A route-tree detour is geometry, not a timing model; a previous maximum-detour-first experiment is not evidence of a useful predictor. Keep the classifier/selector and the timing authority separate. Changing the router to PartialRouter is a different intervention and needs its own comparison.

## Existing PACT RW cooperation to reuse

Upstream already contains `FDAgents/skills/selective_branch_reroute.py`. It starts from native critical-path pins, calls RW `analyze_route_connections`, ranks certificate-safe connections by geometric detour, removes only selected sink branches through RW, writes a scratch DCP, then returns to Vivado for preserved-route repair and measurement. This is a different skill from `critical_net_reroute`; reuse it for a subsequent cooperative trial rather than invent another branch-repair framework. It edits the handoff checkpoint, so it is a checkpoint-cooperation trial, not evidence-only selection.

Its selection rule uses geometry, not the RW timing model. The separate RW MCP tool `report_approx_timing` constructs `TimingManager`/`TimingGraph`; its existence does not mean a particular skill invokes it. That RW stage remains disabled in the first control. Loading readable netlists, unintended helper Vivado startup, RW package integrity and native acceptance still need checking before enabling it on a private design.

## Bounded cooperative mode

`--mode cooperative` reuses the upstream `selective_branch_reroute` skill with one branch/candidate and its original geometric/certificate rules. Set `PACT_VIVADO_ONLY=0`, `PACT_RW_NO_VIVADO=1`, `PACT_RW_BINDING` to a private exact DCP/readable-EDIF/JAR manifest, and `PACT_RW_JVM` to the reviewed Linux libjvm. The strict JPype initializer uses 4 GiB / 2 active processors and reports actual Java/class origin; it refuses an unowned prestarted JVM. Every RW tool call rechecks allocation. No helper Vivado may be started for EDIF extraction; a missing binding is a gate, not a fallback.

Four additional offline binding tests cover exact paired loading, foreign DCP refusal, changed netlist refusal and unowned JVM refusal. This is a runtime/loading adaptation, not a change to either upstream selection or routing algorithm.

## What this fork does not yet establish

The current runner calls two upstream skills directly. It does not invoke the full `python -m FDAgents.agent ... --no-llm` optimization policy or the LLM policy. The seven-tool attach profile is intentionally too narrow for the full optimizer's feature extraction, central measurement and action catalogue. Do not label the skill trial as a PACT system reproduction or as a comparison of the contest finalists.

## Opt-in full-policy native profile

The complete upstream `FDAgents.agent --no-llm` entry can use a restricted native
transport profile:

```bash
export PACT_VIVADO_BACKEND=vsession
export PACT_VSESSION_PROFILE=optimizer-native
export PACT_VIVADO_ONLY=1
```

This adds four original handlers to the default seven: `get_critical_high_fanout_nets`,
`report_timing_path_profile`, `extract_critical_path_cells`, and `phys_opt_design`.
They use the existing recorded Tcl transport. Phys-opt WNS/report/route/checkpoint
fallbacks are already covered by the default tools. Optional structural/operator
tools and isolated workers remain unavailable; their refusal must remain missing
capability/evidence, never substitute successful or invented measurements.
Discovery advertises only the selected profile's tools. Unknown profiles fail
closed. Native mode requires RW disabled before either MCP child starts.

In this profile only, the MCP client copies arguments and supplies the handler's
numeric `timeout` inside the outer client timeout (10s margin, or half the budget
for calls shorter than 20s). A shorter explicit timeout is retained; a longer one
is capped. For example, an outer 4800s phys-opt call receives 4790s internally.
This prevents an omitted argument from silently selecting a short handler default;
it does not extend the policy/session/allocation deadline. The default skill and
owned-process transports keep their prior timeout behavior. A multi-command
report can still exhaust its outer budget; uncertainty blocks further submissions.

Selection, acceptance, clock handling, skill algorithms and scheduler resources
are unchanged. This enables the full policy entry with limited native capabilities,
not the complete action catalogue or a contest reproduction. Submission/replay
finalizers and other Python-side worker entrypoints are outside this MCP allowlist's
control and need separate qualification; do not infer they are safe merely because
their similarly named MCP tools are blocked. The external launcher owns the
pre-agent Slurm guard, original-artifact restore and total deadline. No full-policy
native result is established by the offline profile tests.

## Experimental macro-container placement gate (off by default)

`PACT_PLACEMENT_GATE=non-macro` is allowed only with the existing
`optimizer-native` / `PACT_VIVADO_ONLY=1` context. Strict placement remains the
default. Do not enable this experiment without a separate native baseline census.
The shared `VivadoMCP/placement_profile.tcl` procedure `pact_placement_report`
returns `raw_unplaced`, `certified_macros`, `blocking_unplaced` and diagnostics.
Bootstrap and every candidate measurement use the same procedure.

Only an actual `PRIMITIVE_LEVEL=MACRO` container with nonempty literal descendants
can be certified. Escaped full-NAME glob results are checked again against the
literal name plus slash boundary. Every non-MACRO descendant must explicitly be
LEAF or INTERNAL and PLACED with nonempty LOC/BEL; unknown/missing properties,
empty matches and query failures block certification. No vendor REF_NAME whitelist
or instance-name exemption is used. Raw, macro, certified and blocking counts are
retained in measurement extras; the original unplaced field holds the blocking
count. A fresh native `bitstream_checks` DRC must have zero errors and critical
warnings before adapted placement or measurement completion can pass. This is an
opt-in compatibility experiment, not proof that a particular FPGA design qualifies
or a change to the default contest placement gate. Offline fixtures do not supply
native qualification; if the census fails, leave the flag off.
