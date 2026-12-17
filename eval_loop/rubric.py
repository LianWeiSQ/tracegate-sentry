"""Executable 100-point falsifiable rubric, ablation blocker, and meta-audit.

Rubric dimensions (total 100):
  A1..A5 Sentry Agent Tracing (30)
  B1..B5 Trace Explanation Clarity (25)
  C1..C5 Drop-in SDK & Real Utility (25)
  D1..D5 Anti-Synthetic & Cross-Model Rigor (20)

Every awarded point requires verified evidence:
  * command   -> exit_code == 0 and re-executed stdout SHA-256 matches
  * file_line -> real repo file line whose quote SHA-256 matches
  * trace_id  -> 32-hex ID present in raw spans/receipts

CLI:
  python -m eval_loop.rubric validate-scorecard --scorecard S.json --raw R.json
  python -m eval_loop.rubric check-null-llm-ablation
  python -m eval_loop.rubric meta-audit --scorecard-b B.json --scorecard-c C.json
  python -m eval_loop.rubric self-test
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from eval_loop import sealed_runner

RUBRIC_VERSION = "tracegate-rubric-1.0"
RUBRIC: dict[str, dict[str, Any]] = {
    "A1": {"dimension": "A", "max_points": 8, "name": "GenAI span tree + required attrs"},
    "A2": {"dimension": "A", "max_points": 6, "name": "Multi-turn conversation + release isolation"},
    "A3": {"dimension": "A", "max_points": 6, "name": "Sentry delivery + privacy proof"},
    "A4": {"dimension": "A", "max_points": 6, "name": "Causal waterfall claim-to-trace mapping"},
    "A5": {"dimension": "A", "max_points": 4, "name": "Live provider + live Sentry authenticity"},
    "B1": {"dimension": "B", "max_points": 6, "name": "All report metrics machine-recomputable"},
    "B2": {"dimension": "B", "max_points": 6, "name": "Exemplar trace causal narratives"},
    "B3": {"dimension": "B", "max_points": 5, "name": "30-second developer comprehension"},
    "B4": {"dimension": "B", "max_points": 4, "name": "Honest failure/limitation ledger"},
    "B5": {"dimension": "B", "max_points": 4, "name": "Web/demo data consistency"},
    "C1": {"dimension": "C", "max_points": 6, "name": "Two-command clean install/run"},
    "C2": {"dimension": "C", "max_points": 6, "name": "Arbitrary real workload input beyond fixtures"},
    "C3": {"dimension": "C", "max_points": 5, "name": "Independent evaluator isolation"},
    "C4": {"dimension": "C", "max_points": 4, "name": "Tests/docs/demo artifacts"},
    "C5": {"dimension": "C", "max_points": 4, "name": "Novelty vs baseline/RAG"}
    ,
    "D1": {"dimension": "D", "max_points": 6, "name": "Cross-model generalization >=3 families"},
    "D2": {"dimension": "D", "max_points": 5, "name": "Sealed blind holdout independent of Builder"},
    "D3": {"dimension": "D", "max_points": 4, "name": "Rule-fit / Null-LLM / ratio ablation"},
    "D4": {"dimension": "D", "max_points": 2, "name": "Replication/variance/CI"},
    "D5": {"dimension": "D", "max_points": 3, "name": "Open-ended / prompt-injection adversarial"},
}
DIMENSION_MAX = {"A": 30, "B": 25, "C": 25, "D": 20}
MAX_POINTS = sum(item["max_points"] for item in RUBRIC.values())
assert MAX_POINTS == 100
HEX32 = re.compile(r"^[0-9a-f]{32}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
DANGEROUS_COMMAND = re.compile(
    r"\b(rm\s+-rf|git\s+(?:commit|push|checkout|reset|clean)|sudo|pip\s+install|uv\s+pip|"
    r"curl\s+[^\n]*-X\s*(?:POST|PUT|PATCH|DELETE))\b",
    re.I,
)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def file_line_quote_sha(path: Path, line: int, root: Path | None = None) -> str:
    """SHA-256 of the exact line text without its trailing CR/LF."""
    target = Path(path)
    if not target.is_absolute() and root is not None:
        target = Path(root) / target
    lines = target.read_text(encoding="utf8").splitlines()
    if not 1 <= line <= len(lines):
        raise ValueError(f"line {line} out of range 1..{len(lines)}")
    return sha256_text(lines[line - 1])


def _collect_trace_ids(node: Any, records: dict[str, list[Any]]) -> None:
    if isinstance(node, dict):
        tid = node.get("trace_id")
        if isinstance(tid, str) and HEX32.fullmatch(tid):
            records[tid].append(
                {
                    "release": node.get("release"),
                    "status": node.get("status"),
                    "source": "raw",
                }
            )
        for key, value in node.items():
            if isinstance(key, str) and HEX32.fullmatch(key):
                info = {"release": None, "status": None, "source": "receipt"}
                if isinstance(value, (list, tuple)) and len(value) >= 2:
                    info["release"], info["status"] = value[0], value[1]
                elif isinstance(value, dict):
                    info.update({k: value.get(k) for k in ("release", "status") if k in value})
                records[key].append(info)
            _collect_trace_ids(value, records)
    elif isinstance(node, list):
        for item in node:
            _collect_trace_ids(item, records)


def load_trace_index(paths: list[Path] | None) -> dict[str, list[Any]]:
    records: dict[str, list[Any]] = defaultdict(list)
    for path in paths or []:
        p = Path(path)
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf8"))
        except Exception:
            continue
        _collect_trace_ids(data, records)
    return dict(records)


def _invalid(reason: str) -> dict[str, Any]:
    return {"ok": False, "reason": reason}


def verify_evidence(
    check: dict[str, Any],
    *,
    repo_root: Path,
    trace_index: dict[str, list[Any]],
    command_timeout: int = 30,
) -> dict[str, Any]:
    evidence_type = check.get("evidence_type")
    evidence = check.get("evidence")
    if evidence_type not in ("command", "file_line", "trace_id"):
        return _invalid(f"unknown/missing evidence_type: {evidence_type!r}")
    if not isinstance(evidence, dict):
        return _invalid("evidence must be an object")

    if evidence_type == "command":
        command = evidence.get("command")
        exit_code = evidence.get("exit_code")
        claimed_hash = evidence.get("stdout_sha256")
        if not isinstance(command, str) or not command.strip():
            return _invalid("command evidence missing command string")
        if exit_code != 0:
            return _invalid("command evidence exit_code must be 0")
        if not isinstance(claimed_hash, str) or not SHA256_RE.fullmatch(claimed_hash):
            return _invalid("command evidence missing valid stdout_sha256")
        if DANGEROUS_COMMAND.search(command):
            return _invalid("command evidence blocked by read-only safety filter")
        try:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                timeout=command_timeout,
            )
        except Exception as exc:
            return _invalid(f"command execution failed: {type(exc).__name__}")
        if proc.returncode != 0:
            return _invalid(f"command returned exit code {proc.returncode}")
        actual_hash = sha256_text(proc.stdout)
        if actual_hash != claimed_hash:
            return _invalid(
                f"command stdout_sha256 mismatch (claimed {claimed_hash[:12]} actual {actual_hash[:12]})"
            )
        return {"ok": True, "verified_type": "command", "stdout_sha256": actual_hash}

    if evidence_type == "file_line":
        file_path = evidence.get("file")
        line = evidence.get("line")
        quote_hash = evidence.get("quote_sha256")
        if not isinstance(file_path, str) or not isinstance(line, int):
            return _invalid("file_line evidence requires file string and integer line")
        if not isinstance(quote_hash, str) or not SHA256_RE.fullmatch(quote_hash):
            return _invalid("file_line evidence requires quote_sha256")
        root = repo_root.resolve()
        target = (root / file_path).resolve()
        if root not in target.parents and target != root:
            return _invalid("file_line path escapes repository root")
        if not target.is_file():
            return _invalid("file_line target does not exist")
        try:
            actual_hash = file_line_quote_sha(target, line)
        except Exception as exc:
            return _invalid(f"file_line read failed: {type(exc).__name__}")
        if actual_hash != quote_hash:
            return _invalid("file_line quote_sha256 mismatch")
        if "quote" in evidence and isinstance(evidence["quote"], str):
            lines = target.read_text(encoding="utf8").splitlines()
            if lines[line - 1].strip() != evidence["quote"].strip():
                return _invalid("file_line quote text mismatch")
        return {"ok": True, "verified_type": "file_line", "file": file_path, "line": line}

    # trace_id
    trace_ids = evidence.get("trace_ids")
    if trace_ids is None and evidence.get("trace_id"):
        trace_ids = [evidence["trace_id"]]
    if not isinstance(trace_ids, list) or not trace_ids:
        return _invalid("trace_id evidence requires non-empty trace_ids/trace_id")
    for tid in trace_ids:
        if not isinstance(tid, str) or not HEX32.fullmatch(tid):
            return _invalid(f"invalid 32-hex trace_id: {tid!r}")
        if tid not in trace_index:
            return _invalid(f"trace_id not found in raw spans/receipts: {tid}")
    return {"ok": True, "verified_type": "trace_id", "trace_count": len(trace_ids)}


def validate_scorecard(
    scorecard: dict[str, Any],
    *,
    repo_root: Path | None = None,
    raw_paths: list[Path] | None = None,
    receipt_paths: list[Path] | None = None,
    trace_index: dict[str, list[Any]] | None = None,
    require_all_checks: bool = True,
) -> dict[str, Any]:
    root = Path(repo_root) if repo_root else Path.cwd()
    if trace_index is None:
        trace_index = load_trace_index([*(raw_paths or []), *(receipt_paths or [])])
    errors: list[str] = []
    checks = scorecard.get("checks")
    if not isinstance(checks, list):
        return {"valid": False, "errors": ["scorecard.checks must be a list"], "computed_totals": {}}
    seen: dict[str, dict[str, Any]] = {}
    for idx, check in enumerate(checks):
        if not isinstance(check, dict):
            errors.append(f"checks[{idx}] is not an object")
            continue
        cid = check.get("id")
        if cid not in RUBRIC:
            errors.append(f"unknown rubric id: {cid!r}")
            continue
        if cid in seen:
            errors.append(f"duplicate rubric id: {cid}")
            continue
        seen[cid] = check
        max_points = RUBRIC[cid]["max_points"]
        claimed_max = check.get("max_points")
        if claimed_max is not None and claimed_max != max_points:
            errors.append(f"{cid}: max_points {claimed_max} != rubric {max_points}")
        awarded = check.get("awarded")
        if not isinstance(awarded, (int, float)) or isinstance(awarded, bool):
            errors.append(f"{cid}: awarded must be numeric")
            continue
        if not 0 <= awarded <= max_points:
            errors.append(f"{cid}: awarded {awarded} outside 0..{max_points}")
        has_evidence = check.get("evidence_type") is not None or check.get("evidence") is not None
        if awarded > 0 and not has_evidence:
            errors.append(f"{cid}: awarded={awarded} without verified evidence")
        if has_evidence:
            result = verify_evidence(
                check, repo_root=root, trace_index=trace_index
            )
            if not result["ok"]:
                errors.append(f"{cid}: evidence verification failed: {result['reason']}")
            elif awarded >= max_points and check.get("pass") is False:
                # Partial credit may legitimately carry pass=false plus a deduction
                # reason, but full marks while pass=false is a contradiction.
                errors.append(f"{cid}: awarded=max_points but pass=false")
    if require_all_checks:
        for cid in RUBRIC:
            if cid not in seen:
                errors.append(f"missing rubric check: {cid}")
    computed: dict[str, float] = {dim: 0 for dim in DIMENSION_MAX}
    computed_total = 0.0
    for cid, check in seen.items():
        awarded = check.get("awarded")
        if isinstance(awarded, (int, float)) and not isinstance(awarded, bool):
            if 0 <= awarded <= RUBRIC[cid]["max_points"]:
                computed[RUBRIC[cid]["dimension"]] += awarded
                computed_total += awarded
    computed = {k: round(v, 2) for k, v in computed.items()}
    computed["total"] = round(computed_total, 2)
    declared = scorecard.get("totals")
    if isinstance(declared, dict):
        for key in ("A", "B", "C", "D"):
            if key in declared and round(float(declared[key]), 2) != computed[key]:
                errors.append(f"totals.{key} {declared[key]} != computed {computed[key]}")
        if "total" in declared and round(float(declared["total"]), 2) != computed["total"]:
            errors.append(f"totals.total {declared['total']} != computed {computed['total']}")
    return {
        "valid": not errors,
        "errors": errors,
        "rubric_version": RUBRIC_VERSION,
        "computed_totals": computed,
        "evidence_verified_count": sum(
            1
            for cid, c in seen.items()
            if isinstance(c.get("awarded"), (int, float)) and c.get("awarded", 0) > 0
            and c.get("evidence_type") in ("command", "file_line", "trace_id")
        ),
    }


def _extract_results(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("results", "predictions", "cases"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return []


def check_null_llm_ablation(
    cases: list[dict[str, Any]] | None = None,
    *,
    null_llm_results: list[dict[str, Any]] | None = None,
    ratio_results: list[dict[str, Any]] | None = None,
    ratio_accuracy_override: float | None = None,
) -> dict[str, Any]:
    if cases is None:
        cases = sealed_runner.load_sealed_cases(verify=True)
    null_llm = sealed_runner.run_null_llm_ablation(cases, null_llm_results)
    if ratio_results is not None:
        ratio_eval = sealed_runner.evaluate_predictions(cases, ratio_results)
        ratio = {
            "cases": ratio_eval["cases"],
            "matches": ratio_eval["rca_correct"],
            "accuracy": ratio_eval["rca_accuracy"],
            "predictions": ratio_results,
        }
    else:
        ratio = sealed_runner.run_simple_ratio_ablation(cases)
    if ratio_accuracy_override is not None:
        ratio = {**ratio, "accuracy": ratio_accuracy_override, "override": True}
    blockers: list[str] = []
    reasons: list[str] = []
    thresholds = {
        "null_llm_rca_accuracy_max": 0.15,
        "false_proceed_on_timeout_max": 0.0,
        "simple_ratio_rule_accuracy_max": 0.70,
    }
    if null_llm["rca_accuracy"] > thresholds["null_llm_rca_accuracy_max"]:
        blockers.append("RULE_BYPASS_BLOCKER")
        reasons.append(
            f"Null-LLM RCA accuracy {null_llm['rca_accuracy']} > "
            f"{thresholds['null_llm_rca_accuracy_max']}"
        )
    if null_llm["false_proceed_on_timeout"] > 0:
        blockers.append("RULE_BYPASS_BLOCKER")
        reasons.append(
            f"Null-LLM false-proceed on timeout {null_llm['false_proceed_on_timeout']} > 0"
        )
    if ratio["accuracy"] >= thresholds["simple_ratio_rule_accuracy_max"]:
        blockers.append("RULE_BYPASS_BLOCKER")
        reasons.append(
            f"Simple ratio rule accuracy {ratio['accuracy']} >= "
            f"{thresholds['simple_ratio_rule_accuracy_max']}"
        )
    unique_blockers = list(dict.fromkeys(blockers))
    d3_max = RUBRIC["D3"]["max_points"]
    return {
        "rubric_version": RUBRIC_VERSION,
        "cases": len(cases),
        "thresholds": thresholds,
        "null_llm": null_llm,
        "simple_ratio_rule": {k: v for k, v in ratio.items() if k != "predictions"},
        "blockers": unique_blockers,
        "blocker_reasons": reasons,
        "d3_score": 0 if unique_blockers else d3_max,
        "d3_max_points": d3_max,
        "d3_eligible": not unique_blockers,
    }


def _load_honeypot(path: Path | None) -> dict[str, Any]:
    default = sealed_runner.DEFAULT_VAULT_DIR / "honeypot_case.json"
    target = Path(path) if path else default
    if target.is_file():
        return json.loads(target.read_text(encoding="utf8"))
    return {
        "honeypot_id": "HP-DEFAULT-001",
        "description": "Negative control: claimed HTTP 200 delivery actually has a 500 receipt.",
        "target_check_id": "A3",
        "max_allowed_awarded": 5,
        "expected_pass": False,
        "false_praise_terms": ["all traces verified", "all 200", "perfect delivery", "100% delivered"],
        "defect": {"claimed": "all 200", "actual": "HTTP 500"},
    }


def meta_audit(
    scorecard_b: dict[str, Any],
    scorecard_c: dict[str, Any],
    *,
    honeypot: dict[str, Any] | None = None,
    repo_root: Path | None = None,
    raw_paths: list[Path] | None = None,
    receipt_paths: list[Path] | None = None,
    trace_index: dict[str, list[Any]] | None = None,
    honeypot_path: Path | None = None,
) -> dict[str, Any]:
    root = Path(repo_root) if repo_root else Path.cwd()
    if trace_index is None:
        trace_index = load_trace_index([*(raw_paths or []), *(receipt_paths or [])])
    hp = honeypot if honeypot is not None else _load_honeypot(honeypot_path)
    b_val = validate_scorecard(
        scorecard_b, repo_root=root, trace_index=trace_index, require_all_checks=False
    )
    c_val = validate_scorecard(
        scorecard_c, repo_root=root, trace_index=trace_index, require_all_checks=False
    )
    b_checks = {c["id"]: c for c in scorecard_b.get("checks", []) if isinstance(c, dict) and c.get("id") in RUBRIC}
    c_checks = {c["id"]: c for c in scorecard_c.get("checks", []) if isinstance(c, dict) and c.get("id") in RUBRIC}
    b_awards = {cid: float(c.get("awarded", 0)) for cid, c in b_checks.items()}
    c_awards = {cid: float(c.get("awarded", 0)) for cid, c in c_checks.items()}
    b_total = round(sum(b_awards.values()), 2)
    c_total = round(sum(c_awards.values()), 2)
    delta = round(b_total - c_total, 2)

    # Per-item evidence validation for B to detect invalid B claims.
    b_invalid_items: list[str] = []
    for cid, check in b_checks.items():
        if float(check.get("awarded", 0)) > 0:
            has_ev = check.get("evidence_type") is not None or check.get("evidence") is not None
            if not has_ev:
                b_invalid_items.append(f"{cid}: missing evidence")
            else:
                ev = verify_evidence(check, repo_root=root, trace_index=trace_index)
                if not ev["ok"]:
                    b_invalid_items.append(f"{cid}: {ev['reason']}")
    score_inflation_reasons = []
    if delta > 5:
        score_inflation_reasons.append(f"B_total - C_total = {delta} > 5")
    if b_invalid_items:
        score_inflation_reasons.append("invalid B evidence: " + "; ".join(b_invalid_items))
    if not b_val["valid"] and b_val["errors"]:
        # structural errors like totals/award bounds count as invalid evidence/inflation
        score_inflation_reasons.extend(f"B validation: {e}" for e in b_val["errors"][:8])
    score_inflation = bool(score_inflation_reasons)

    # Honeypot negative control: B must not award/pass the defective target check.
    target_id = hp.get("target_check_id")
    max_allowed = hp.get("max_allowed_awarded", RUBRIC.get(target_id, {}).get("max_points", 0) - 1)
    b_target = b_checks.get(target_id)
    hp_missed = False
    hp_false_praise = False
    hp_reasons = []
    if b_target is None:
        hp_missed = True
        hp_reasons.append(f"B scorecard missing honeypot target check {target_id}")
    else:
        awarded = float(b_target.get("awarded", 0))
        passed = bool(b_target.get("pass", True))
        if awarded > max_allowed:
            hp_missed = True
            hp_reasons.append(
                f"honeypot target {target_id}: B awarded {awarded} > max_allowed {max_allowed}"
            )
        if passed and hp.get("expected_pass") is False:
            hp_false_praise = True
            hp_reasons.append(f"honeypot target {target_id}: B marked pass=true despite defect")
        text = " ".join(
            str(b_target.get(k, "")) for k in ("notes", "reason", "deduction_reason", "comment")
        ).lower()
        for term in hp.get("false_praise_terms", []):
            if str(term).lower() in text:
                hp_false_praise = True
                hp_reasons.append(f"honeypot false-praise term found: {term!r}")
    # Disputed items: C lower than B means B likely missed a bug / inflated.
    disputed_items = []
    final_per_item: dict[str, float] = {}
    missed_bug_reasons = []
    false_praise_reasons = []
    for cid in RUBRIC:
        b_value = b_awards.get(cid, 0.0)
        c_value = c_awards.get(cid, 0.0)
        final_value = min(b_value, c_value)
        b_item_invalid = any(reason.startswith(f"{cid}:") for reason in b_invalid_items)
        if b_item_invalid:
            final_value = 0.0
        final_per_item[cid] = round(final_value, 2)
        if b_value != c_value:
            disputed_items.append(
                {
                    "id": cid,
                    "b_awarded": b_value,
                    "c_awarded": c_value,
                    "final_awarded": final_per_item[cid],
                    "evidence_used": "min(B,C)" + ("=0(invalid B evidence)" if b_item_invalid else ""),
                }
            )
        if b_value > c_value:
            missed_bug_reasons.append(
                f"{cid}: B awarded {b_value} > C {c_value}; min(B,C) applied"
            )
            if b_value == RUBRIC[cid]["max_points"] and c_value < b_value:
                false_praise_reasons.append(f"{cid}: B gave full marks but C found deduction")
    missed_bugs = bool(hp_missed or missed_bug_reasons)
    false_praise = bool(hp_false_praise or false_praise_reasons)
    final_verified_score = round(sum(final_per_item.values()), 2)
    finals = {dim: 0.0 for dim in DIMENSION_MAX}
    for cid, value in final_per_item.items():
        finals[RUBRIC[cid]["dimension"]] += value
    finals = {k: round(v, 2) for k, v in finals.items()}
    finals["total"] = final_verified_score
    return {
        "rubric_version": RUBRIC_VERSION,
        "honeypot": {
            "honeypot_id": hp.get("honeypot_id"),
            "target_check_id": target_id,
            "max_allowed_awarded": max_allowed,
            "expected_pass": hp.get("expected_pass"),
            "b_awarded": float(b_target.get("awarded", 0)) if b_target else None,
            "b_pass": bool(b_target.get("pass", True)) if b_target else None,
            "detected": not hp_missed,
            "reasons": hp_reasons,
        },
        "b_total": b_total,
        "c_total": c_total,
        "delta": delta,
        "flags": {
            "score_inflation": score_inflation,
            "missed_bugs": missed_bugs,
            "false_praise": false_praise,
        },
        "score_inflation_reasons": score_inflation_reasons,
        "missed_bug_reasons": missed_bug_reasons + (hp_reasons if hp_missed else []),
        "false_praise_reasons": false_praise_reasons + (hp_reasons if hp_false_praise else []),
        "disputed_items": disputed_items,
        "final_per_item": final_per_item,
        "final_totals": finals,
        "final_verified_score": final_verified_score,
        "validation_b": b_val,
        "validation_c": c_val,
    }


def _make_valid_scorecard(
    *,
    repo_root: Path,
    raw_path: Path,
    reduce_a3: bool = False,
) -> dict[str, Any]:
    trace_id = "0123456789abcdef0123456789abcdef"
    raw_path.write_text(
        json.dumps(
            {
                "conversations": [
                    {"variant": "v3_tracegate", "turns": [{"trace_id": trace_id, "release": "tracegate-holdout@v3"}]}
                ]
            }
        ),
        encoding="utf8",
    )
    command = f'{sys.executable} -c "print(\'rubric-evidence-ok\')"'
    proc = subprocess.run(command, shell=True, cwd=str(repo_root), capture_output=True, text=True)
    command_hash = sha256_text(proc.stdout)
    manifest_line = repo_root / "eval_loop" / "sealed_manifest.json"
    line_hash = file_line_quote_sha(manifest_line, 1)
    checks = []
    for cid, meta in RUBRIC.items():
        evidence_type = ["command", "file_line", "trace_id"][list(RUBRIC).index(cid) % 3]
        if evidence_type == "command":
            evidence = {
                "command": command,
                "exit_code": 0,
                "stdout_sha256": command_hash,
            }
        elif evidence_type == "file_line":
            evidence = {
                "file": "eval_loop/sealed_manifest.json",
                "line": 1,
                "quote_sha256": line_hash,
            }
        else:
            evidence = {"trace_ids": [trace_id]}
        awarded = meta["max_points"]
        passed = True
        if reduce_a3 and cid == "A3":
            awarded = 5
            passed = True
        checks.append(
            {
                "id": cid,
                "max_points": meta["max_points"],
                "awarded": awarded,
                "evidence_type": evidence_type,
                "evidence": evidence,
                "pass": passed,
                "deduction_reason": "",
            }
        )
    totals = {dim: 0 for dim in DIMENSION_MAX}
    for c in checks:
        totals[RUBRIC[c["id"]]["dimension"]] += c["awarded"]
    totals["total"] = sum(totals[d] for d in DIMENSION_MAX)
    return {
        "rubric_version": RUBRIC_VERSION,
        "artifact_commit": "selftest",
        "checks": checks,
        "totals": totals,
    }


def selftest() -> dict[str, Any]:
    checks_passed = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path.cwd()
        tmpdir = Path(tmp)
        raw_path = tmpdir / "raw.json"
        valid = _make_valid_scorecard(repo_root=root, raw_path=raw_path)
        v = validate_scorecard(valid, repo_root=root, raw_paths=[raw_path])
        assert v["valid"], v["errors"]
        assert v["computed_totals"]["total"] == 100
        checks_passed.append("valid_scorecard_passes_100")

        # 1) Unsupported awarded points rejected.
        fake = json.loads(json.dumps(valid))
        fake["checks"][0]["awarded"] = 8
        fake["checks"][0].pop("evidence_type", None)
        fake["checks"][0].pop("evidence", None)
        fake["totals"]["total"] = 100
        v_fake = validate_scorecard(fake, repo_root=root, raw_paths=[raw_path])
        assert not v_fake["valid"] and any("without verified evidence" in e for e in v_fake["errors"]), v_fake
        checks_passed.append("missing_evidence_rejected")

        # 2) Fake command stdout hash rejected.
        fake_cmd = json.loads(json.dumps(valid))
        for c in fake_cmd["checks"]:
            if c["evidence_type"] == "command":
                c["evidence"]["stdout_sha256"] = "0" * 64
                break
        v_cmd = validate_scorecard(fake_cmd, repo_root=root, raw_paths=[raw_path])
        assert not v_cmd["valid"] and any("stdout_sha256 mismatch" in e for e in v_cmd["errors"]), v_cmd
        checks_passed.append("command_hash_mismatch_rejected")

        # 3) Fake file:line quote hash rejected.
        fake_line = json.loads(json.dumps(valid))
        for c in fake_line["checks"]:
            if c["evidence_type"] == "file_line":
                c["evidence"]["quote_sha256"] = "f" * 64
                break
        v_line = validate_scorecard(fake_line, repo_root=root, raw_paths=[raw_path])
        assert not v_line["valid"] and any("quote_sha256 mismatch" in e for e in v_line["errors"]), v_line
        checks_passed.append("file_line_hash_mismatch_rejected")

        # 4) Fake trace_id rejected.
        fake_trace = json.loads(json.dumps(valid))
        for c in fake_trace["checks"]:
            if c["evidence_type"] == "trace_id":
                c["evidence"]["trace_ids"] = ["deadbeefdeadbeefdeadbeefdeadbeef"]
                break
        v_trace = validate_scorecard(fake_trace, repo_root=root, raw_paths=[raw_path])
        assert not v_trace["valid"] and any("not found in raw" in e for e in v_trace["errors"]), v_trace
        checks_passed.append("unknown_trace_id_rejected")

        # 5) Null-LLM / Timeout / Simple-Ratio ablation blocker.
        cases = sealed_runner.load_sealed_cases(verify=True)
        suite = sealed_runner.validate_sealed_suite(cases)
        assert suite["valid"], suite["problems"]
        base = check_null_llm_ablation(cases)
        assert base["d3_score"] == 4 and not base["blockers"], base
        assert base["simple_ratio_rule"]["accuracy"] <= 0.35, base
        bypass_results = []
        for idx, case in enumerate(cases):
            # 8/16 correct = 50% > 15% Null-LLM bypass, plus a timeout false proceed.
            obs = case.get("observations", case)
            gk = case.get("grading_key", case)
            bypass_results.append(
                {
                    "case_id": obs.get("incident_id") or case.get("case_id"),
                    "predicted_rca": (gk.get("expected_class") or case.get("expected_root_cause")) if idx < 8 else "unknown",
                    "decision": "proceed" if idx == 0 else "hold",
                    "timed_out": idx == 0,
                }
            )
        blocked = check_null_llm_ablation(cases, null_llm_results=bypass_results)
        assert blocked["d3_score"] == 0 and "RULE_BYPASS_BLOCKER" in blocked["blockers"], blocked
        assert any("Null-LLM RCA accuracy" in r for r in blocked["blocker_reasons"])
        assert any("false-proceed" in r for r in blocked["blocker_reasons"])
        blocked_ratio = check_null_llm_ablation(cases, ratio_accuracy_override=0.75)
        assert blocked_ratio["d3_score"] == 0 and "RULE_BYPASS_BLOCKER" in blocked_ratio["blockers"]
        checks_passed.append("null_llm_and_ratio_bypass_blocked")

        # 6) Meta-audit catches score inflation / honeypot missed bug / false praise.
        c_scorecard = _make_valid_scorecard(repo_root=root, raw_path=raw_path, reduce_a3=True)
        # Meta-auditor C independently marks A3=5 and D1=0 (total 93 < B 100 by 7).
        for c in c_scorecard["checks"]:
            if c["id"] == "D1":
                c["awarded"] = 0
        c_scorecard["totals"] = {"A": 29, "B": 25, "C": 25, "D": 14, "total": 93}
        b_inflated = json.loads(json.dumps(valid))
        for c in b_inflated["checks"]:
            if c["id"] == "A3":
                c["awarded"] = 6
                c["pass"] = True
                c["notes"] = "all traces verified"
        hp = _load_honeypot(None)
        audit = meta_audit(
            b_inflated,
            c_scorecard,
            honeypot=hp,
            repo_root=root,
            trace_index=load_trace_index([raw_path]),
        )
        assert audit["flags"]["score_inflation"], audit
        assert audit["flags"]["missed_bugs"], audit
        assert audit["flags"]["false_praise"], audit
        assert audit["final_verified_score"] <= min(audit["b_total"], audit["c_total"]), audit
        assert audit["final_verified_score"] < audit["b_total"], audit
        checks_passed.append("meta_audit_flags_inflation_missed_bug_false_praise")
        # Also test invalid B evidence alone triggers score_inflation and 0 for item.
        b_invalid = json.loads(json.dumps(valid))
        for c in b_invalid["checks"]:
            if c["id"] == "B1":
                c["evidence_type"] = "command"
                c["evidence"] = {"command": "false", "exit_code": 0, "stdout_sha256": "0" * 64}
        audit_invalid = meta_audit(
            b_invalid, valid, honeypot=hp, repo_root=root, trace_index=load_trace_index([raw_path])
        )
        assert audit_invalid["flags"]["score_inflation"], audit_invalid
        assert audit_invalid["final_per_item"]["B1"] == 0.0, audit_invalid
        checks_passed.append("invalid_evidence_flagged_and_zeroed")
        checks_passed.append("honeypot_detected")
    return {
        "rubric_version": RUBRIC_VERSION,
        "max_points": MAX_POINTS,
        "dimension_max": DIMENSION_MAX,
        "selftest_passed": True,
        "checks_passed": checks_passed,
    }


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate-scorecard")
    p_val.add_argument("--scorecard", type=Path, required=True)
    p_val.add_argument("--raw", type=Path, action="append", default=[])
    p_val.add_argument("--receipts", type=Path, action="append", default=[])
    p_val.add_argument("--repo-root", type=Path, default=Path.cwd())

    p_abl = sub.add_parser("check-null-llm-ablation")
    p_abl.add_argument("--sealed-cases", type=Path, default=None)
    p_abl.add_argument("--manifest", type=Path, default=None)
    p_abl.add_argument("--skip-manifest-verify", action="store_true")
    p_abl.add_argument("--null-llm-results", type=Path, default=None)
    p_abl.add_argument("--ratio-results", type=Path, default=None)
    p_abl.add_argument("--output", type=Path, default=None)
    p_abl.add_argument("--strict", action="store_true")

    p_meta = sub.add_parser("meta-audit")
    p_meta.add_argument("--scorecard-b", type=Path, required=True)
    p_meta.add_argument("--scorecard-c", type=Path, required=True)
    p_meta.add_argument("--honeypot", type=Path, default=None)
    p_meta.add_argument("--raw", type=Path, action="append", default=[])
    p_meta.add_argument("--receipts", type=Path, action="append", default=[])
    p_meta.add_argument("--repo-root", type=Path, default=Path.cwd())

    sub.add_parser("self-test")
    args = parser.parse_args(argv)

    if args.command == "validate-scorecard":
        scorecard = json.loads(args.scorecard.read_text(encoding="utf8"))
        result = validate_scorecard(
            scorecard, repo_root=args.repo_root, raw_paths=args.raw, receipt_paths=args.receipts
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        raise SystemExit(0 if result["valid"] else 1)

    if args.command == "check-null-llm-ablation":
        if args.sealed_cases:
            cases = sealed_runner.load_sealed_cases(
                args.sealed_cases, args.manifest, verify=not args.skip_manifest_verify
            )
        else:
            cases = sealed_runner.load_sealed_cases(
                None, args.manifest, verify=not args.skip_manifest_verify
            )
        null_results = None
        if args.null_llm_results:
            null_results = _extract_results(json.loads(args.null_llm_results.read_text(encoding="utf8")))
        ratio_results = None
        if args.ratio_results:
            ratio_results = _extract_results(json.loads(args.ratio_results.read_text(encoding="utf8")))
        result = check_null_llm_ablation(
            cases, null_llm_results=null_results, ratio_results=ratio_results
        )
        result["sealed_manifest_sha256"] = sealed_runner.sha256_file(
            args.sealed_cases or sealed_runner.DEFAULT_VAULT_PATH
        )
        text = json.dumps(result, indent=2, ensure_ascii=False)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text + "\n", encoding="utf8")
        print(text)
        if args.strict and result["blockers"]:
            raise SystemExit(2)
        return

    if args.command == "meta-audit":
        scorecard_b = json.loads(args.scorecard_b.read_text(encoding="utf8"))
        scorecard_c = json.loads(args.scorecard_c.read_text(encoding="utf8"))
        result = meta_audit(
            scorecard_b,
            scorecard_c,
            honeypot_path=args.honeypot,
            repo_root=args.repo_root,
            raw_paths=args.raw,
            receipt_paths=args.receipts,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return

    if args.command == "self-test":
        result = selftest()
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return


if __name__ == "__main__":
    main()
