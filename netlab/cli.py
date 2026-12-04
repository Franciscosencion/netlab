"""netlab command line: validate, render, deploy, destroy."""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

import yaml
from pydantic import ValidationError

from .engine import EngineError, Result, resolve
from .lint import lint
from .models import Design, FabricIntent
from .render import write_lab
from .runtime import clab_command


def load_lab(lab_dir: Path) -> tuple[Design, FabricIntent]:
    design = Design.model_validate(yaml.safe_load((lab_dir / "design.yaml").read_text()))
    intent = FabricIntent.model_validate(yaml.safe_load((lab_dir / "intent.yaml").read_text()))
    return design, intent


def build(lab_dir: Path) -> Result:
    design, intent = load_lab(lab_dir)
    return resolve(design, intent)


def _images(pairs: list[str]) -> dict[str, str]:
    out = {}
    for p in pairs or []:
        if "=" not in p:
            raise SystemExit(f"--image expects platform=image, got {p!r}")
        k, v = p.split("=", 1)
        out[k] = v
    return out


def _containerlab(args: argparse.Namespace, verb: str, topo: Path) -> int:
    if not shutil.which("containerlab"):
        print("containerlab not found on PATH", file=sys.stderr)
        return 1
    cmd = clab_command(args.runtime, verb, topo)
    print("+", " ".join(cmd))
    return subprocess.call(cmd)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="netlab", description="Design + intent -> running lab")
    sub = p.add_subparsers(dest="cmd", required=True)

    def lab_args(sp, out=True):
        sp.add_argument("lab", type=Path, help="folder with design.yaml and intent.yaml")
        if out:
            sp.add_argument("-o", "--out", type=Path, help="output folder (default <lab>/build)")
            sp.add_argument(
                "--image", action="append", metavar="PLATFORM=IMAGE",
                help="override an image, e.g. ceos=kind-registry:5000/ceos:4.36.3.2M",
            )

    lab_args(sub.add_parser("validate", help="check design and intent, print allocations"), out=False)
    lab_args(sub.add_parser("render", help="write configs and containerlab topology"))
    for verb in ("deploy", "destroy"):
        sp = sub.add_parser(verb, help=f"render, then containerlab {verb}")
        lab_args(sp)
        sp.add_argument("--runtime", choices=["docker", "c9s"], default="docker")

    sp = sub.add_parser("serve", help="run the web UI and API")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8080)
    sp.add_argument("--home", type=Path, help="lab store folder (default ~/.netlab)")
    sp.add_argument(
        "--fake-runtime", action="store_true",
        help="simulate deploys without containers (demo / UI testing)",
    )

    args = p.parse_args(argv)
    if args.cmd == "serve":
        from .api.app import serve

        serve(args.host, args.port, args.home, args.fake_runtime)
        return 0
    try:
        result = build(args.lab)
    except ValidationError as e:
        print(f"invalid input:\n{e}", file=sys.stderr)
        return 2
    except EngineError as e:
        print(f"design and intent do not fit: {e}", file=sys.stderr)
        return 2

    problems = lint(result)
    for msg in problems:
        print(f"lint: {msg}", file=sys.stderr)
    if problems:
        return 3

    if args.cmd == "validate":
        print(yaml.safe_dump(result.allocations.as_dict(), sort_keys=False), end="")
        print(f"ok: {len(result.switches)} switches, {len(result.hosts)} hosts")
        return 0

    out = args.out or (args.lab / "build")
    topo = write_lab(result, out, _images(args.image))
    print(f"wrote {topo} and {len(result.switches)} configs in {out / 'configs'}")
    if args.cmd == "render":
        return 0
    return _containerlab(args, args.cmd, topo)


if __name__ == "__main__":
    raise SystemExit(main())
