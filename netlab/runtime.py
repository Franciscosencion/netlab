"""Lab runtimes: how a rendered topology is deployed and observed.

Docker  -> containerlab (default runtime)
c9s     -> containerlab --runtime c9s (Clabernetes on Kubernetes)
fake    -> no containers; simulates deploy/destroy for demos and UI tests
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path


def kubeconfig() -> str:
    return os.environ.get("KUBECONFIG", str(Path.home() / ".kube" / "config"))


def clab_command(runtime: str, verb: str, topo: Path, non_interactive: bool = False) -> list[str]:
    """Build the containerlab command line. sudo -n never prompts (for the API server)."""
    cmd = ["sudo", "-n"] if non_interactive else ["sudo"]
    if runtime == "c9s":
        cmd.append(f"CLAB_KUBECONFIG={kubeconfig()}")
    cmd.append("containerlab")
    if runtime == "c9s":
        cmd += ["--runtime", "c9s"]
    cmd += [verb, "-t", str(topo)]
    if verb == "deploy":
        cmd.append("--reconfigure")
    if verb == "destroy":
        cmd.append("--cleanup")
    return cmd


def exec_hint(runtime: str, lab: str, node: str, topo: Path, is_switch: bool = True) -> str:
    if runtime == "docker":
        return f"docker exec -it clab-{lab}-{node} {'Cli' if is_switch else 'bash'}"
    cmd = "Cli -c \"show ip bgp summary\"" if is_switch else "ip -br addr"
    return (
        f"sudo CLAB_KUBECONFIG={kubeconfig()} containerlab --runtime c9s exec -t {topo} "
        f"--label clab-node-name={node} --cmd '{cmd}'"
    )


async def _run_json(cmd: list[str]) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    out, _ = await proc.communicate()
    return proc.returncode or 0, out.decode(errors="replace")


def _pod_node(pod_name: str) -> str:
    # Deployment pods are named <node>-<replicaset hash>-<pod hash>
    parts = pod_name.rsplit("-", 2)
    return parts[0] if len(parts) == 3 else pod_name


async def node_status(runtime: str, lab: str, nodes: list[str], fake_state: dict | None = None) -> dict:
    """Return {node: {"state": running|starting|stopped|unknown, "detail": str}}."""
    status = {n: {"state": "stopped", "detail": ""} for n in nodes}
    if runtime == "fake":
        for n in nodes:
            status[n] = (fake_state or {}).get(n, status[n])
        return status

    if runtime == "c9s":
        if not shutil.which("kubectl"):
            return {n: {"state": "unknown", "detail": "kubectl not found"} for n in nodes}
        rc, out = await _run_json(
            ["kubectl", "get", "pods", "-n", f"c9s-{lab}", "-o", "json", "--kubeconfig", kubeconfig()]
        )
        if rc != 0:
            return status  # namespace absent = not deployed
        for pod in json.loads(out).get("items", []):
            node = _pod_node(pod["metadata"]["name"])
            if node not in status:
                continue
            phase = pod.get("status", {}).get("phase", "Unknown")
            cs = pod.get("status", {}).get("containerStatuses", [])
            ready = bool(cs) and all(c.get("ready") for c in cs)
            state = "running" if phase == "Running" and ready else "starting"
            if phase in ("Failed", "Unknown"):
                state = "unknown"
            status[node] = {"state": state, "detail": f"{phase}, {sum(c.get('ready', False) for c in cs)}/{len(cs)} ready"}
        return status

    # docker
    if not shutil.which("docker"):
        return {n: {"state": "unknown", "detail": "docker not found"} for n in nodes}
    rc, out = await _run_json(
        ["docker", "ps", "-a", "--filter", f"label=containerlab={lab}", "--format", "{{json .}}"]
    )
    if rc != 0:
        return {n: {"state": "unknown", "detail": out.strip()[:200]} for n in nodes}
    prefix = f"clab-{lab}-"
    for line in out.splitlines():
        if not line.strip():
            continue
        c = json.loads(line)
        name = c.get("Names", "")
        node = name[len(prefix):] if name.startswith(prefix) else None
        if node in status:
            running = c.get("State") == "running"
            status[node] = {"state": "running" if running else "stopped", "detail": c.get("Status", "")}
    return status
