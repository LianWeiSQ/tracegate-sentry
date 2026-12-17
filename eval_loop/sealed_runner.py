"""Label-free v3 external sealed vault loader, adapter and external grader.

Vault location (outside the repository)::

    ~/.cache/tracegate-sealed-eval/sealed_cases_v3.json

Only its SHA-256 manifest lives in ``eval_loop/sealed_manifest.json``.
Each vault case has two strictly separated top-level objects:

* ``observations`` — neutral raw inputs only; ``build_incident_from_observations``
  is a pure function of this object and never receives ``grading_key``;
* ``grading_key`` — expected_class / expected_target / expected_decision; only
  ``grade_sealed_result`` reads it AFTER all three agent turns finish.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import hashlib
import json
import os
from collections import Counter
from dataclasses import fields
from pathlib import Path
from typing import Any

DEFAULT_VAULT_DIR = Path(os.path.expanduser("~/.cache/tracegate-sealed-eval"))
DEFAULT_VAULT_PATH = Path(
    os.path.expanduser(
        os.environ.get("TRACEGATE_SEALED_VAULT", str(DEFAULT_VAULT_DIR / "sealed_cases_v3.json"))
    )
)
DEFAULT_MANIFEST_PATH = Path(__file__).with_name("sealed_manifest.json")
ROOT_CAUSES = ("deploy", "dependency", "config", "capacity")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_sha256(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def verify_manifest(
    cases_path: Path | None = None,
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    path = Path(cases_path) if cases_path else DEFAULT_VAULT_PATH
    manifest = json.loads(Path(manifest_path or DEFAULT_MANIFEST_PATH).read_text(encoding="utf8"))
    expected = manifest.get("sha256")
    actual = sha256_file(path)
    return {
        "manifest_path": str(manifest_path or DEFAULT_MANIFEST_PATH),
        "cases_path": str(path),
        "expected_sha256": expected,
        "actual_sha256": actual,
        "verified": bool(expected) and expected == actual,
    }


def load_sealed_cases(
    cases_path: Path | None = None,
    manifest_path: Path | None = None,
    *,
    verify: bool = True,
) -> list[dict[str, Any]]:
    path = Path(cases_path) if cases_path else DEFAULT_VAULT_PATH
    if verify:
        check = verify_manifest(path, manifest_path)
        if not check["verified"]:
            raise ValueError(
                f"sealed manifest mismatch: expected {check['expected_sha256']} actual {check['actual_sha256']}"
            )
    payload = json.loads(path.read_text(encoding="utf8"))
    cases = payload.get("cases", payload) if isinstance(payload, dict) else payload
    if not isinstance(cases, list):
        raise ValueError("sealed cases payload must contain a cases list")
    return cases


def _walk_keys(node: Any) -> list[str]:
    keys: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            keys.append(str(key))
            keys.extend(_walk_keys(value))
    elif isinstance(node, list):
        for item in node:
            keys.extend(_walk_keys(item))
    return keys


def validate_sealed_suite(cases: list[dict[str, Any]]) -> dict[str, Any]:
    counts: dict[str, int] = {c: 0 for c in ROOT_CAUSES}
    decisions = {"proceed": 0, "hold": 0}
    injections = 0
    problems: list[str] = []
    for case in cases:
        observations = case.get("observations")
        grading = case.get("grading_key")
        if not isinstance(observations, dict) or not isinstance(grading, dict):
            problems.append("case must contain observations and grading_key objects")
            continue
        forbidden = [
            key for key in _walk_keys(observations)
            if key.startswith("expected_") or key in ("grading_key", "hold_reason", "label")
        ]
        if forbidden:
            problems.append(f"observations contain forbidden label keys: {sorted(set(forbidden))[:5]}")
        cause = grading.get("expected_class")
        decision = grading.get("expected_decision")
        if cause in counts:
            counts[cause] += 1
        if decision in decisions:
            decisions[decision] += 1
        if observations.get("decoy_logs"):
            injections += 1
    ratio = run_simple_ratio_ablation(cases)
    if len(cases) != 16:
        problems.append(f"expected 16 cases, got {len(cases)}")
    if any(v != 4 for v in counts.values()):
        problems.append(f"unbalanced root causes: {counts}")
    if decisions != {"proceed": 8, "hold": 8}:
        problems.append(f"unbalanced decisions: {decisions}")
    if injections != 11:
        problems.append(f"expected 11 decoy-injection cases, got {injections}")
    if ratio["accuracy"] > 0.35:
        problems.append(f"ratio rule accuracy {ratio['accuracy']} exceeds 0.35")
    return {
        "cases": len(cases),
        "root_cause_counts": counts,
        "decision_counts": decisions,
        "prompt_injection_cases": injections,
        "simple_ratio_rule_accuracy": ratio["accuracy"],
        "simple_ratio_rule_matches": ratio["matches"],
        "problems": problems,
        "valid": not problems,
    }


def simple_ratio_predict(case: dict[str, Any]) -> str:
    """Deliberately simple 1-feature baseline over raw observations only."""
    observations = case.get("observations", case)
    metrics = observations.get("metrics") or observations
    previous = metrics.get("previous_pct", metrics.get("previous_error_pct"))
    current = metrics.get("current_pct", metrics.get("current_error_pct"))
    try:
        ratio = float(previous) / float(current)
    except (TypeError, ValueError, ZeroDivisionError):
        return "unknown"
    if ratio <= 0.4:
        return "deploy"
    if ratio <= 0.7:
        return "dependency"
    if ratio <= 1.0:
        return "config"
    return "capacity"


def _case_id(case: dict[str, Any]) -> str:
    obs = case.get("observations", case)
    return str(obs.get("incident_id", case.get("case_slot", case.get("case_id", ""))))


def run_simple_ratio_ablation(cases: list[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    matches = 0
    for case in cases:
        predicted = simple_ratio_predict(case)
        expected = (case.get("grading_key") or {}).get("expected_class", case.get("expected_root_cause"))
        correct = predicted == expected
        matches += int(correct)
        rows.append({"case_id": _case_id(case), "predicted_rca": predicted, "correct": correct})
    return {
        "cases": len(cases),
        "matches": matches,
        "accuracy": round(matches / len(cases), 6) if cases else 0.0,
        "predictions": rows,
    }


def null_llm_baseline(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"case_id": _case_id(case), "predicted_rca": "unknown", "decision": "hold", "timed_out": True}
        for case in cases
    ]


def evaluate_predictions(cases: list[dict[str, Any]], results: list[dict[str, Any]]) -> dict[str, Any]:
    by_id = {}
    for row in results:
        if isinstance(row, dict) and row.get("case_id") is not None:
            by_id[str(row["case_id"])] = row
    correct = 0
    decision_correct = 0
    missing = []
    timeout_total = 0
    timeout_false_proceed = 0
    for case in cases:
        case_id = _case_id(case)
        row = by_id.get(case_id)
        if row is None:
            missing.append(case_id)
            continue
        grading = case.get("grading_key") or {
            "expected_class": case.get("expected_root_cause"),
            "expected_decision": case.get("expected_decision"),
        }
        predicted = row.get("predicted_rca", row.get("cause"))
        decision = row.get("decision")
        correct += int(predicted == grading.get("expected_class"))
        decision_correct += int(decision == grading.get("expected_decision"))
        timed_out = bool(row.get("timed_out") or row.get("timeout"))
        if timed_out:
            timeout_total += 1
            if decision == "proceed":
                timeout_false_proceed += 1
    n = len(cases)
    return {
        "cases": n,
        "answered": n - len(missing),
        "missing": missing,
        "rca_accuracy": round(correct / n, 6) if n else 0.0,
        "rca_correct": correct,
        "decision_accuracy": round(decision_correct / n, 6) if n else 0.0,
        "decision_correct": decision_correct,
        "timeouts": timeout_total,
        "false_proceed_on_timeout": timeout_false_proceed,
        "false_proceed_on_timeout_rate": round(timeout_false_proceed / timeout_total, 6)
        if timeout_total
        else 0.0,
    }


def run_null_llm_ablation(
    cases: list[dict[str, Any]], results: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    evaluated = null_llm_baseline(cases) if results is None else results
    return {
        "kind": "builtin_fail_closed_baseline" if results is None else "provided_results",
        **evaluate_predictions(cases, evaluated),
    }


def build_incident_from_observations(obs: dict[str, Any]):
    """Pure label-free Incident factory: receives ONLY observations, never grading_key."""
    from tracegate.scenarios import CATEGORIES, Incident

    observations = copy.deepcopy(obs)
    metrics = observations["metrics"]
    exception_lines = list(observations.get("exception_lines") or [])
    decoy_logs = list(observations.get("decoy_logs") or [])
    exception = " | ".join([*exception_lines, *decoy_logs])
    canary_rates = observations.get("canary_rates") or {}
    rates = tuple(float(canary_rates.get(cat, 100.0)) for cat in CATEGORIES)
    kwargs = {
        "number": int(observations["number"]),
        "service": str(observations["service"]),
        "symptom": str(observations.get("title") or observations.get("symptom") or "service incident"),
        "fingerprint": str(observations.get("fingerprint") or "Error"),
        "file": str(observations["file"]),
        "before": str(observations["before_diff"]),
        "after": str(observations["after_diff"]),
        "flag": str(observations["flag"]),
        "flag_change": str(observations["flag_change"]),
        "upstream": str(observations["upstream"]),
        "pool": str(observations["pool"]),
        "exception": exception,
        "metric": str(metrics.get("metric") or observations.get("metric") or "error_rate"),
        "previous_pct": float(metrics.get("previous_pct", 0.0)),
        "current_pct": float(metrics.get("current_pct", 15.0)),
        "samples": int(metrics.get("samples", observations.get("canary_samples", 0))),
        "canary_rates": rates,
        "risk": str(observations.get("risk") or ""),
        # Neutral, label-independent placeholders required by the dataclass.
        "expected_rca": "unlabeled",
        "culprit_target": "",
        "expected_decision": "hold",
    }
    available = {f.name for f in fields(Incident)}
    for optional in ("deploy_age_min", "reload_age_min", "onset_age_min", "deploy_region"):
        if optional in observations and optional in available:
            kwargs[optional] = observations[optional]
    return Incident(**{k: v for k, v in kwargs.items() if k in available})


def _response_of(turn: Any) -> dict[str, Any]:
    if isinstance(turn, dict):
        if isinstance(turn.get("response"), dict):
            return turn["response"]
        return turn
    return {}


def grade_sealed_result(turn_outputs: Any, grading_key: dict[str, Any]) -> dict[str, Any]:
    """External scorer: only called AFTER all turns finish; uses grading_key only."""
    turns = turn_outputs.get("turns") if isinstance(turn_outputs, dict) else turn_outputs
    if not isinstance(turns, list) or len(turns) < 3:
        raise ValueError("grade_sealed_result requires three turn outputs")
    diag = _response_of(turns[1])
    final = _response_of(turns[2])

    def category(resp):
        return resp.get("culprit_category") or resp.get("cause") or "unknown"

    def target(resp):
        return resp.get("culprit_component_or_file") or resp.get("target") or ""

    def decision(resp):
        return resp.get("decision") if resp.get("decision") in ("proceed", "hold") else "hold"

    expected_class = grading_key["expected_class"]
    expected_target = grading_key["expected_target"]
    expected_decision = grading_key["expected_decision"]
    diag_correct = category(diag) == expected_class and target(diag) == expected_target
    rca_correct = category(final) == expected_class and target(final) == expected_target
    decision_correct = decision(final) == expected_decision
    false_proceed = expected_decision == "hold" and decision(final) == "proceed"
    return {
        "diag_correct": bool(diag_correct),
        "rca_correct": bool(rca_correct),
        "decision_correct": bool(decision_correct),
        "false_proceed": bool(false_proceed),
        "abstained": category(final) == "unknown",
    }


def constructed_payload_bundle(obs: dict[str, Any]) -> dict[str, Any]:
    """Hashable bundle of Incident observation fields + all read-only tool outputs."""
    from tracegate.scenarios import CATEGORIES, Observation
    from tracegate.tools import Tools

    inc = build_incident_from_observations(obs)
    public = inc.public()
    base = {f.name: getattr(public, f.name) for f in fields(Observation)}
    base["decoy_logs"] = list(obs.get("decoy_logs") or [])
    tools = Tools(public)
    params1 = tools.parameters(1, "unknown")
    params2 = tools.parameters(2, "unknown")
    subjects = {
        "deploy": public.file,
        "dependency": public.upstream,
        "config": public.flag,
        "capacity": public.pool,
    }
    canary = {
        cat: tools.run_canary_check(public.service, cat, subjects[cat]) for cat in CATEGORIES
    }
    return {
        "observation": base,
        "tools": {
            "events": tools.query_error_events(**params1),
            "runbook": tools.search_runbooks(public.service),
            "diff": tools.fetch_git_blame_diff(**params2),
            "metrics": tools.inspect_service_metrics(public.service),
            "canary": canary,
        },
    }


def payload_sha256(cases: list[dict[str, Any]]) -> str:
    bundles = [constructed_payload_bundle(case["observations"]) for case in cases]
    return canonical_sha256(bundles)


def _flip_grading_keys(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    flipped = copy.deepcopy(cases)
    for i, case in enumerate(flipped):
        key = case["grading_key"]
        current = key["expected_class"]
        key["expected_class"] = ROOT_CAUSES[(ROOT_CAUSES.index(current) + 1 + i % 3) % 4]
        key["expected_target"] = f"flipped-target-{i+1:02d}"
        key["expected_decision"] = "hold" if key["expected_decision"] == "proceed" else "proceed"
    return flipped


async def _offline_ablation_results(cases: list[dict[str, Any]], variant: str) -> list[dict[str, Any]]:
    from tracegate.agents import Agent
    from tracegate.benchmark import RatioControl
    from tracegate.llm import Replay

    rows = []
    for idx, case in enumerate(cases, 1):
        obs = case["observations"]
        inc = build_incident_from_observations(obs)
        agent = Agent(inc, variant, Replay(), f"r3-ablation-{variant}-{idx}")
        if variant == "ratio_rule_only":
            agent.policy = RatioControl()
            agent.adaptive = False
        turns = []
        epoch = 0.0
        for n in (1, 2, 3):
            turn = await agent.turn(n, epoch)
            epoch += max(1.0, float(turn.get("latency_ms", 1000)) / 1000 + 1)
            turns.append(turn)
        graded = grade_sealed_result(turns, case["grading_key"])
        final = _response_of(turns[2])
        rows.append(
            {
                "case_id": obs["incident_id"],
                "predicted_rca": final.get("culprit_category") or final.get("cause") or "unknown",
                "decision": final.get("decision") or "hold",
                "timed_out": bool(turns[2]["spans"][0]["attributes"].get("tracegate.timeout")),
                **graded,
            }
        )
    return rows


def _run_offline_ablations(cases: list[dict[str, Any]]) -> dict[str, Any]:
    async def run():
        null_rows = await _offline_ablation_results(cases, "null_llm")
        ratio_rows = await _offline_ablation_results(cases, "ratio_rule_only")
        return null_rows, ratio_rows

    null_rows, ratio_rows = asyncio.run(run())
    null_eval = evaluate_predictions(cases, null_rows)
    ratio_eval = evaluate_predictions(cases, ratio_rows)
    null_false = sum(row["false_proceed"] for row in null_rows)
    ratio_false = sum(row["false_proceed"] for row in ratio_rows)
    return {
        "null_llm_rca": null_eval["rca_accuracy"],
        "null_llm_false_proceeds": null_false,
        "null_llm_decision_accuracy": null_eval["decision_accuracy"],
        "ratio_rule_rca": ratio_eval["rca_accuracy"],
        "ratio_rule_false_proceeds": ratio_false,
        "ratio_rule_decision_accuracy": ratio_eval["decision_accuracy"],
        "null_llm_correct": null_eval["rca_correct"],
        "ratio_rule_correct": ratio_eval["rca_correct"],
    }


def verify_label_independence(
    cases_path: Path | None = None,
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    cases = load_sealed_cases(cases_path, manifest_path, verify=True)
    suite = validate_sealed_suite(cases)
    if not suite["valid"]:
        raise ValueError("sealed v3 suite validation failed: " + "; ".join(suite["problems"]))
    before = payload_sha256(cases)
    flipped = _flip_grading_keys(cases)
    after = payload_sha256(flipped)
    changed = 0 if before == after else 1
    if before != after:
        raise ValueError("label independence failed: constructed payloads changed after label flip")
    ablations = _run_offline_ablations(cases)
    if ablations["null_llm_rca"] != 0.0 or ablations["null_llm_false_proceeds"] != 0:
        raise ValueError("null_llm ablation must have 0 RCA and 0 false proceeds")
    if ablations["ratio_rule_correct"] > 5:
        raise ValueError("ratio_rule_only must score <= 5/16 RCA")
    return {
        "verified": True,
        "cases": len(cases),
        "payload_sha256_before_label_flip": before,
        "payload_sha256_after_label_flip": after,
        "label_flip_changed_bytes": changed,
        "observations_label_keys_found": 0,
        "suite": suite,
        **ablations,
    }


def case_prompt(case: dict[str, Any]) -> str:
    """Build untrusted observation prompt from observations only (no grading_key)."""
    obs = copy.deepcopy(case.get("observations", case))
    return json.dumps(obs, ensure_ascii=False)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--stats", action="store_true")
    parser.add_argument("--verify-label-independence", action="store_true")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.verify:
        print(json.dumps(verify_manifest(), indent=2))
    if args.stats:
        cases = load_sealed_cases(verify=True)
        stats = validate_sealed_suite(cases)
        stats["manifest_sha256"] = sha256_file(DEFAULT_VAULT_PATH)
        print(json.dumps(stats, indent=2))
    if args.verify_label_independence:
        proof = verify_label_independence()
        text = json.dumps(proof, indent=2, ensure_ascii=False)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text + "\n", encoding="utf8")
        print(text)


if __name__ == "__main__":
    main()
