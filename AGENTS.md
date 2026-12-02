# Experiment boundaries

Reuse upstream PACT skills, MCP tools and validation. Keep integration commits separate from experiment results. Do not commit private RTL, DCP/EDIF payloads, internal reports, credentials or bridge endpoint tokens.

Farm login nodes are for lightweight file management and job submission only. EDA, DCP analysis and compute-heavy agents require a verified real active Slurm allocation on its compute node before startup. No login fallback. In vsession mode attach to the existing externally owned Vivado; never spawn, restart, kill or renew it. A timeout is not proof the backend command ended. Never modify another user's processes.

Offline tests are transport/control tests, not FPGA timing evidence. Keep the input checkpoint immutable and outputs isolated; full validation is required before promotion.
