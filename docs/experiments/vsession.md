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
- Transport and local safety tests: pending.
- Native experiment: pending network/VPN, allocation and licence.
- No FPGA result is implied by an offline test.

## Runtime contract

Run the PACT process in the same verified allocation/node as the existing session. Provide the external `tools/vivado_session/vsession.py` path and session directory. No workbench source is copied into this fork. The adapter reuses its allocation guard and recorded-command function. It neither allocates resources nor starts/releases Vivado.

Select `PACT_VIVADO_BACKEND=vsession` explicitly. Missing/expired/wrong-node session, command errors or observation failures must fail closed. On a command timeout, stop submitting and inspect the existing session; never replay automatically or restart it. Keep this research session exclusive during a trial because the loaded design is mutable shared state.

Private baseline identities, paths and native results belong in the private experiment workbench, not this public fork.
