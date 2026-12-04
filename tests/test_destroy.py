"""Destroy must leave nothing Clabernetes could rebuild (stand-in kubectl, no cluster)."""
from __future__ import annotations

import os
import stat

import pytest

from netlab.api.app import Job, Jobs


@pytest.fixture
def anyio_backend():
    return "asyncio"


def kubectl(tmp_path, monkeypatch, behaviour: str):
    """behaviour: 'gone' | 'until-delete' | 'stuck'"""
    b = tmp_path / "bin"; b.mkdir(exist_ok=True)
    state, log = tmp_path / "deleted", tmp_path / "calls"
    script = f'''#!/bin/sh
echo "$*" >> {log}
case "$*" in
  *" get namespace "*)
    if [ "{behaviour}" = gone ] || {{ [ "{behaviour}" = until-delete ] && [ -f {state} ]; }}; then
      echo 'Error from server (NotFound): namespaces "c9s-dc1" not found'; exit 1
    fi
    echo namespace/c9s-dc1; exit 0 ;;
  *" get topologies"*) printf 'topology.c9s.run/dc1\\nnode.c9s.run/iedub02-lf01\\ndeployment.apps/iedub02-lf01\\n'; exit 0 ;;
  *" delete namespace "*) touch {state}; echo 'namespace "c9s-dc1" deleted'; exit 0 ;;
  *" delete "*) echo "deleted"; exit 0 ;;
esac
'''
    (b / "kubectl").write_text(script)
    (b / "kubectl").chmod(0o755)
    monkeypatch.setenv("PATH", f"{b}:{os.environ['PATH']}")
    return log


@pytest.mark.anyio
async def test_destroy_confirmed_when_namespace_gone(tmp_path, monkeypatch):
    kubectl(tmp_path, monkeypatch, "gone")
    job = Job(1, "dc1", "destroy", "c9s")
    assert await Jobs()._c9s_gone(job, wait=1, settle=0.2, step=0.05)
    assert job.log[-1] == "[netlab] c9s-dc1 is gone; the lab is destroyed"


@pytest.mark.anyio
async def test_leftovers_removed_topology_first(tmp_path, monkeypatch):
    calls = kubectl(tmp_path, monkeypatch, "until-delete")
    job = Job(1, "dc1", "destroy", "c9s")
    assert await Jobs()._c9s_gone(job, wait=2, settle=0.1, step=0.05)
    text = "\n".join(job.log)
    assert "Left behind:" in text and "topology.c9s.run/dc1" in text
    deletes = [l for l in calls.read_text().splitlines() if " delete " in l]
    assert "topologies.c9s.run" in deletes[0]          # the Topology goes first
    assert deletes[-1].endswith("delete namespace c9s-dc1 --wait=false")
    assert job.log[-1].endswith("the lab is destroyed")


@pytest.mark.anyio
async def test_stuck_namespace_fails_the_job_with_details(tmp_path, monkeypatch):
    kubectl(tmp_path, monkeypatch, "stuck")
    job = Job(1, "dc1", "destroy", "c9s")
    assert not await Jobs()._c9s_gone(job, wait=0.3, settle=0.1, step=0.05)
    assert any("still there after" in l for l in job.log)
    assert job.log[-1].startswith("[netlab] check with: kubectl -n c9s-dc1 get")
