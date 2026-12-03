"""Attach to an externally owned workbench session; no allocation or tool startup."""
from functools import lru_cache
import importlib.util
import json
import math
import os
import time
from pathlib import Path

_uncertain = False

# Capabilities of the existing-session adapter, not changes to upstream policy.
BOUNDED_SKILL_TOOLS = frozenset({
    "open_checkpoint", "write_checkpoint", "report_route_status", "report_timing_summary",
    "get_wns", "extract_critical_path_pins", "run_tcl",
})
OPTIMIZER_NATIVE_TOOLS = BOUNDED_SKILL_TOOLS | frozenset({
    "get_critical_high_fanout_nets", "report_timing_path_profile",
    "extract_critical_path_cells", "phys_opt_design",
})


def allowed_tools() -> frozenset[str]:
    """Resolve an explicit attach profile; never enable workers by implication."""
    profile = os.environ.get("PACT_VSESSION_PROFILE", "bounded-skill")
    if profile == "bounded-skill":
        return BOUNDED_SKILL_TOOLS
    if profile == "optimizer-native":
        if os.environ.get("PACT_VIVADO_ONLY") != "1":
            raise RuntimeError("optimizer-native requires PACT_VIVADO_ONLY=1; RW is unavailable")
        return OPTIMIZER_NATIVE_TOOLS
    raise RuntimeError("Unknown PACT_VSESSION_PROFILE; refusing capability fallback")


def tool_arguments(name: str, arguments: dict, timeout: float) -> dict:
    """Give native handlers an inner deadline inside the client's wait budget.

    Every tool in this profile declares a numeric timeout.  Preserve shorter
    explicit budgets and caller dictionaries; leave the original skill profile
    and owned-process transport unchanged.
    """
    if not enabled():
        return arguments
    allowed = allowed_tools()
    if os.environ.get("PACT_VSESSION_PROFILE", "bounded-skill") != "optimizer-native" or name not in allowed:
        return arguments
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Native command timeout must be positive and finite")
    inner = timeout - min(10.0, timeout / 2.0)
    explicit = arguments.get("timeout", inner)
    if isinstance(explicit, bool) or not isinstance(explicit, (int, float)) or not math.isfinite(explicit) or explicit <= 0:
        raise ValueError("Explicit native tool timeout must be positive and finite")
    return {**arguments, "timeout": min(explicit, inner)}


def enabled() -> bool:
    backend = os.environ.get("PACT_VIVADO_BACKEND", "owned")
    if backend not in {"owned", "vsession"}:
        raise RuntimeError("Unknown PACT_VIVADO_BACKEND; refusing fallback")
    return backend == "vsession"


@lru_cache(maxsize=4)
def _load(path: str):
    spec = importlib.util.spec_from_file_location("pact_external_" + Path(path).stem, path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load existing workbench module")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def mark_uncertain(reason: str):
    global _uncertain
    _uncertain = True
    directory = os.environ.get("PACT_VSESSION_DIR")
    if not directory:
        raise RuntimeError("Cannot record uncertain session without PACT_VSESSION_DIR")
    marker = Path(directory) / "pact-uncertain.json"
    try:
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    with os.fdopen(fd, "w") as f:
        json.dump({"reason": reason, "time": time.time(), "pid": os.getpid()}, f)


def require_known_outcome():
    directory = os.environ.get("PACT_VSESSION_DIR")
    if _uncertain or (directory and any((Path(directory) / name).exists() for name in
                           ("pact-uncertain.json", "pact-inflight.json"))):
        raise RuntimeError("Session outcome uncertain; inspect externally before any further submission")


def verify(timeout: float = 300):
    """Reuse the workbench guard before connecting, on the real execution node."""
    require_known_outcome()
    if not enabled():
        raise RuntimeError("vsession backend not selected")
    allowed_tools()
    if not os.environ.get("SLURM_JOB_ID", "").isdigit():
        raise RuntimeError("No real SLURM_JOB_ID; no connection or tool startup")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("A positive finite command timeout is required")
    script = Path(os.environ["PACT_VSESSION_SCRIPT"]).expanduser().resolve(strict=True)
    session = Path(os.environ["PACT_VSESSION_DIR"]).expanduser().resolve(strict=True)
    meta = json.loads((session / "meta.json").read_text())
    if Path(meta["harness"]).resolve() != script.parent:
        raise RuntimeError("Session belongs to a different staged harness")
    guard = _load(str(script.parent.parent / "slurm_job.py"))
    observation = guard.observe()
    if observation["jobId"] != str(meta["job"]):
        raise RuntimeError("Session and active allocation differ")
    r = meta["resources"]
    guard.validate_observation({"resources": {
        "partition": r["partition"], "cpus": r["cpus"],
        "memoryMiB": r["memGiB"] * 1024,
        "workloadSeconds": math.ceil(timeout),
    }}, observation)
    if guard.remaining_seconds(observation["job"].get("TimeLimit", "")) != int(r["hours"] * 3600):
        raise RuntimeError("Allocation walltime differs from session request")
    return _load(str(script)), session


def run(command: str, timeout: float = 300) -> str:
    global _uncertain
    require_known_outcome()
    bridge, session = verify(timeout)
    refusal = bridge.refuse(command, allow_write=True)
    if refusal:
        raise RuntimeError(refusal)
    inflight = session / "pact-inflight.json"
    fd = os.open(inflight, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"pid": os.getpid(), "time": time.time(), "timeoutSeconds": timeout}, f)
    try:
        _, record, text = bridge.run_recorded(
            session, command, who="pact", note="PACT Vivado MCP / existing-session transport",
            timeout=timeout,
        )
    except Exception:
        mark_uncertain("Bridge request raised before an authoritative outcome")
        raise
    if record["status"] in {"ok", "tcl-error"}:
        inflight.unlink()
    else:
        mark_uncertain(record["status"])
    if record["status"] != "ok" or record["code"] != 0:
        raise RuntimeError(f"Existing session {record['status']}; no restart/replay. {text[-2000:]}")
    return text.strip()
