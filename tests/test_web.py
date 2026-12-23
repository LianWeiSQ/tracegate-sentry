"""Offline static deployment checks, including a blocked-benchmark Doctor startup."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


@pytest.fixture(scope="module")
def builder():
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(ROOT))
        from web import build_web_bundle

        yield build_web_bundle


def test_entire_uncompressed_site_fits_budget_and_rebuilds(tmp_path, builder):
    filename = tmp_path / "sample.json"
    stats = builder.build_bundle(output_path=filename)
    assert (WEB / "sample_benchmark.json").read_bytes() == filename.read_bytes()
    actual = sum(
        (WEB / name).stat().st_size
        for name in ("index.html", "app.js", "styles.css", "sample_benchmark.json")
    )
    assert actual == stats["static_bytes"] < 400_000


def test_web_preserves_span_trees_and_receipts(builder):
    raw = json.loads(builder.DEFAULT_INPUT.read_bytes())
    bundle = json.loads(builder.DEFAULT_OUTPUT.read_bytes())
    assert bundle["summary"] == raw["summary"]
    assert bundle["sentry_receipts"] == raw["sentry_receipts"]
    live = [c for c in raw["conversations"] if c["sentry_eligible"]]
    assert len(live) == len(bundle["conversations"]) == 48
    for row, public in zip(live, bundle["conversations"], strict=True):
        assert row["conversation_id"] == public["conversation_id"]
        for turn, shown in zip(row["turns"], public["turns"], strict=True):
            for span in shown["spans"]:
                index, *values = span["attributes"]
                span["attributes"] = dict(zip(bundle["span_attribute_keys"][index], values, strict=True))
            assert shown == builder.compact_turn(turn)


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js required for browser-free JS check")
@pytest.mark.parametrize(
    "sample,expected",
    [
        ("token-blowup", "36,000"),
        ("retry-storm", "3 broken · 2 dup"),
        ("mcp-silent-error", "Silent MCP Error"),
        ("guarded", "HEALTHY"),
    ],
)
def test_doctor_diagnoses_before_benchmark_download(sample, expected):
    # A never-resolving /api/health must not delay local sample analysis.
    script = """
const fs = require('node:fs');
const vm = require('node:vm');
const elements = new Map();
let start;
const panes = ['doctor','rigor','explorer'].map(v => ({
  id: 'view-' + v, classList: {toggle(_, on) { this.active = on; }}
}));
const document = {
  addEventListener(_,callback) {start = callback;},
  querySelectorAll(selector) {return selector === '.view-pane' ? panes : [];},
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, {addEventListener() {}});
    return elements.get(id);
  }
};
const app = {document,URLSearchParams,location:{search:'?tab=doctor&sample='+process.argv[1]},
             fetch:() => new Promise(()=>{})};
vm.runInNewContext(fs.readFileSync('web/app.js','utf8'),app);
start();
if (!panes[0].classList.active || panes[1].classList.active || panes[2].classList.active) process.exit(2);
console.log(elements.get('doctor-report').innerHTML);
"""
    out = subprocess.check_output(["node", "-e", script, sample], cwd=ROOT, text=True, timeout=5)
    assert expected in out and "NaN" not in out
