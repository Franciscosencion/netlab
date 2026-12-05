"""The intent guide's examples must be valid intents, so the help cannot drift from the code."""
import html
import re
from pathlib import Path

import pytest
import yaml

from netlab.models import FabricIntent

GUIDE = Path(__file__).resolve().parent.parent / "netlab" / "api" / "static" / "help" / "intent.html"


def examples():
    text = GUIDE.read_text()
    return [html.unescape(m) for m in re.findall(r"<pre class=\"help-code\" data-example>(.*?)</pre>", text, re.S)]


def test_guide_has_an_example_per_kind():
    kinds = [next(k for k in ("pools", "branch", "campus") if f"\n  {k}:" in e) for e in examples()]
    assert sorted(kinds) == ["branch", "campus", "pools"]


@pytest.mark.parametrize("example", examples(), ids=["fabric", "branch", "campus"])
def test_examples_are_valid_intents(example):
    doc = {"apiVersion": "netlab.io/v1", "kind": "FabricIntent", "metadata": {"name": "mylab"},
           **yaml.safe_load(example)}
    FabricIntent.model_validate(doc)


HELP = GUIDE.parent


@pytest.mark.parametrize("tab", ["design", "intent", "render", "lab", "topology"])
def test_every_tab_has_a_guide_whose_links_lead_somewhere(tab):
    text = (HELP / f"{tab}.html").read_text()
    targets = re.findall(r'href="#([a-z]-[a-z]+)"', text)
    assert targets, tab
    for target in targets:
        assert f'id="{target}"' in text, (tab, target)
    assert len(re.findall(r"<section id=", text)) == len(targets)  # every section is in the nav
