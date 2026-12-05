"""File-based lab store. One folder per lab, a numbered snapshot per save.

    $NETLAB_HOME/labs/<lab>/design.yaml
    $NETLAB_HOME/labs/<lab>/intent.yaml
    $NETLAB_HOME/labs/<lab>/revisions/<n>/{design,intent}.yaml
    $NETLAB_HOME/labs/<lab>/build/            rendered output of the last render/deploy

Postgres replaces this once several people share one server; the API only talks to Store.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import yaml

from .models import Design, FabricIntent

NAME_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,57}[a-z0-9])?$")
EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


class StoreError(ValueError):
    pass


def default_home() -> Path:
    return Path(os.environ.get("NETLAB_HOME", Path.home() / ".netlab"))


def _dump(data: dict) -> str:
    return yaml.safe_dump(data, sort_keys=False, width=120)


def design_to_yaml(design: Design) -> str:
    data = design.model_dump(mode="json", exclude_none=True)
    data["links"] = [[f"{l['a']['node']}:{l['a']['iface']}", f"{l['b']['node']}:{l['b']['iface']}"] for l in data["links"]]
    if not data.get("defaults"):
        data.pop("defaults", None)
    if data.get("mgmt_gateway") == "172.20.20.1":
        data.pop("mgmt_gateway")
    for n in data["nodes"].values():
        for flag in ("internet", "mlag"):
            if not n.get(flag):
                n.pop(flag, None)
    return _dump(data)


def blank_design(name: str) -> str:
    return _dump(
        {"apiVersion": "netlab.io/v1", "kind": "Design", "metadata": {"name": name},
         "nodes": {}, "links": []}
    )


def blank_intent(name: str) -> str:
    return f"""apiVersion: netlab.io/v1
kind: FabricIntent
metadata:
  name: {name}
spec:
  design: {name}
  pools:
    loopback: 10.0.0.0/24
    vtep: 10.0.1.0/24
    p2p: 10.255.0.0/22
    asn:
      spine: 65000
      leaf: 65101-65199
  underlay:
    protocol: ebgp
  overlay:
    type: evpn-vxlan
    vtep_roles: [leaf]
    route_server_roles: [spine]
  tenants: []
  attachments: []
"""


class Store:
    def __init__(self, home: Path | None = None):
        self.root = (home or default_home()) / "labs"
        self.root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ paths

    def lab_dir(self, name: str) -> Path:
        if not NAME_RE.fullmatch(name):
            raise StoreError(f"invalid lab name {name!r}: lowercase letters, digits and '-'")
        return self.root / name

    def _existing(self, name: str) -> Path:
        d = self.lab_dir(name)
        if not (d / "design.yaml").exists():
            raise KeyError(name)
        return d

    def build_dir(self, name: str) -> Path:
        return self._existing(name) / "build"

    # ------------------------------------------------------------ queries

    def list(self) -> list[dict]:
        out = []
        for d in sorted(self.root.iterdir()):
            if (d / "design.yaml").exists():
                out.append({"name": d.name, "revision": self.revision(d.name)})
        return out

    def revision(self, name: str) -> int:
        revs = self._existing(name) / "revisions"
        nums = [int(p.name) for p in revs.iterdir() if p.name.isdigit()] if revs.exists() else []
        return max(nums, default=0)

    def read(self, name: str) -> dict:
        d = self._existing(name)
        return {
            "name": name,
            "revision": self.revision(name),
            "design_yaml": (d / "design.yaml").read_text(),
            "intent_yaml": (d / "intent.yaml").read_text(),
        }

    def load_design(self, name: str) -> Design:
        d = self._existing(name)
        return Design.model_validate(yaml.safe_load((d / "design.yaml").read_text()))

    def load(self, name: str) -> tuple[Design, FabricIntent]:
        d = self._existing(name)
        design = Design.model_validate(yaml.safe_load((d / "design.yaml").read_text()))
        intent = FabricIntent.model_validate(yaml.safe_load((d / "intent.yaml").read_text()))
        return design, intent

    # ------------------------------------------------------------ writes

    def create(self, name: str, example: str | None = None) -> dict:
        d = self.lab_dir(name)
        if d.exists():
            raise StoreError(f"lab {name!r} already exists")
        if example:
            src = EXAMPLES / example
            if not (src / "design.yaml").exists():
                raise StoreError(f"unknown example {example!r}")
            design = yaml.safe_load((src / "design.yaml").read_text())
            design["metadata"]["name"] = name
            design_text = _dump(design)
            if (src / "intent.yaml").exists():
                intent = yaml.safe_load((src / "intent.yaml").read_text())
                intent["metadata"]["name"] = name
                intent["spec"]["design"] = name
                intent_text = _dump(intent)
            else:  # a design-only example, made to be deployed with no configuration
                intent_text = blank_intent(name)
        else:
            design_text, intent_text = blank_design(name), blank_intent(name)
        d.mkdir(parents=True)
        (d / "design.yaml").write_text(design_text)
        (d / "intent.yaml").write_text(intent_text)
        self._snapshot(name)
        return self.read(name)

    def save_design(self, name: str, design: Design) -> int:
        if design.metadata.name != name:
            raise StoreError(f"design metadata.name must be {name!r}")
        (self._existing(name) / "design.yaml").write_text(design_to_yaml(design))
        return self._snapshot(name)

    def save_intent(self, name: str, text: str) -> int:
        intent = FabricIntent.model_validate(yaml.safe_load(text))
        if intent.spec.design != name:
            raise StoreError(f"intent spec.design must be {name!r}")
        (self._existing(name) / "intent.yaml").write_text(text)
        return self._snapshot(name)

    def delete(self, name: str) -> None:
        shutil.rmtree(self._existing(name))

    def _snapshot(self, name: str) -> int:
        d = self._existing(name)
        rev = self.revision(name) + 1
        snap = d / "revisions" / str(rev)
        snap.mkdir(parents=True)
        shutil.copy(d / "design.yaml", snap / "design.yaml")
        shutil.copy(d / "intent.yaml", snap / "intent.yaml")
        return rev

    @staticmethod
    def examples() -> list[str]:
        return sorted(p.name for p in EXAMPLES.iterdir() if (p / "design.yaml").exists())
