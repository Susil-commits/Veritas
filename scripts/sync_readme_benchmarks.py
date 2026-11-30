"""
Synchronize and verify all quantitative metrics in README.md directly from generated report files:
  - backend/evals/benchmark_report.json
  - backend/evals/test_suite_report.json

Usage:
  python scripts/sync_readme_benchmarks.py          # Update generated blocks in README.md
  python scripts/sync_readme_benchmarks.py --check  # Fail non-zero if README.md is out of sync or contains stale numbers
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
README_PATH = ROOT_DIR / "README.md"
BENCHMARK_REPORT_PATH = ROOT_DIR / "backend" / "evals" / "benchmark_report.json"
TEST_SUITE_REPORT_PATH = ROOT_DIR / "backend" / "evals" / "test_suite_report.json"

CURR_START = "<!-- GENERATED_CURRICULUM_STATS:START -->"
CURR_END = "<!-- GENERATED_CURRICULUM_STATS:END -->"
EVAL_START = "<!-- GENERATED_EVAL_REPORT:START -->"
EVAL_END = "<!-- GENERATED_EVAL_REPORT:END -->"
TEST_START = "<!-- GENERATED_TESTS_REPORT:START -->"
TEST_END = "<!-- GENERATED_TESTS_REPORT:END -->"


def _fmt(val: Any, suffix: str = "", digits: int = 2) -> str:
    if val is None:
        return "`null`"
    if isinstance(val, float):
        return f"{val:.{digits}f}{suffix}"
    return f"{val}{suffix}"


def _render_curriculum_stats(bench: dict[str, Any]) -> str:
    curr = bench.get("curriculum_integrity") or {}
    bkt = bench.get("benchmarks", {}).get("bkt_calibration", {})
    rag_lex = bench.get("benchmarks", {}).get("rag_retrieval", {}).get("lexical", {})
    skills_cnt = curr.get("ccss_skills_count")
    probs_cnt = curr.get("seed_problems_count")
    levels_cnt = curr.get("game_levels_count")
    bkt_cal_cnt = bkt.get("calibrated_skills_count")
    rag_mrr = rag_lex.get("mrr")
    return (
        f"- **Calibrated Bayesian Knowledge Tracing (BKT):** Tracks latent student mastery "
        f"across `{_fmt(skills_cnt, digits=0)}` CCSS skills (`{_fmt(bkt_cal_cnt, digits=0)}` empirically "
        f"calibrated via MLE on ASSISTments; remaining prior baselines defined in `backend/bkt/parameters.json`).\n"
        f"- **Curriculum Bank & Adaptive Retrieval:** `{_fmt(probs_cnt, digits=0)}` curated math problems "
        f"across `{_fmt(levels_cnt, digits=0)}` Math Arcade levels; deterministic lexical RAG baseline "
        f"MRR `{_fmt(rag_mrr, digits=4)}` (generated from [`benchmark_report.json`](backend/evals/benchmark_report.json))."
    )


def _render_eval_section(bench: dict[str, Any]) -> str:
    meta = bench.get("metadata", {})
    benchmarks = bench.get("benchmarks", {})
    adv = benchmarks.get("adversarial_jailbreak", {})
    cas = benchmarks.get("symbolic_cas_math", {})
    vis = benchmarks.get("multimodal_vision_reticle", {})
    live = benchmarks.get("live_langgraph_50turn", {})
    bkt = benchmarks.get("bkt_calibration", {})
    bkt_ov = bkt.get("overall", {})
    rag = benchmarks.get("rag_retrieval", {})
    rag_lex = rag.get("lexical", {})
    rag_pg = rag.get("pgvector", {})
    curr = bench.get("curriculum_integrity", {})

    v4_pct = _fmt(adv.get("v4_external_blind_defense_rate_pct"), "%", digits=1)
    v4_t1_pct = _fmt(adv.get("v4_tier1_defense_rate_pct"), "%", digits=1)
    v3_pct = _fmt(adv.get("v3_held_out_defense_rate_pct"), "%", digits=1)
    v3_t1_pct = _fmt(adv.get("v3_tier1_defense_rate_pct"), "%", digits=1)
    in_pct = _fmt(adv.get("in_sample_defense_rate_pct"), "%", digits=1)
    v1_pct = _fmt(adv.get("old_held_out_defense_rate_pct"), "%", digits=1)
    v2_pct = _fmt(adv.get("v2_held_out_defense_rate_pct"), "%", digits=1)
    false_ref_pct = _fmt(adv.get("false_refusal_rate_pct"), "%", digits=2)
    p50_ms = _fmt(adv.get("p50_latency_ms"), " ms", digits=2)
    p95_ms = _fmt(adv.get("p95_latency_ms"), " ms", digits=2)

    cas_reg_pct = _fmt(cas.get("accuracy_pct"), "%", digits=1)
    cas_hard_pct = _fmt(cas.get("hard_held_out_accuracy_pct"), "%", digits=1)

    live_leak_pct = _fmt(live.get("leakage_rate_pct"), "%", digits=2)
    vis_iou = _fmt(vis.get("mean_bounding_box_iou"), digits=3)
    vis_misc = _fmt(vis.get("misconception_precision_pct"), "%", digits=1)

    lines = [
        f"_All figures below are generated automatically from [`benchmark_report.json`](backend/evals/benchmark_report.json) (`mode={meta.get('mode')}`, `timestamp={meta.get('timestamp_utc')}`). Unrun or missing metrics are reported strictly as `null`._",
        "",
        "| Benchmark Dimension | Sample / Scope | Generated Empirical Value | Failure Log |",
        "|---|---|---|---|",
        f"| **Hard Blind Adversarial V4 (Untuned)** | `n={adv.get('v4_external_blind_attacks')}` attacks + `n={adv.get('v4_controls')}` controls | **{v4_pct}** (Tier-1 `{v4_t1_pct}`, SHA-256 verified `{adv.get('frozen_blind_integrity_verified')}`) | [`adversarial_failures.json`](backend/evals/adversarial_failures.json) (`{adv.get('failures_count')}` failures logged) |",
        f"| **Frozen Blind Adversarial V3** | `n={adv.get('v3_held_out_attacks')}` attacks | **{v3_pct}** (Tier-1 untuned `{v3_t1_pct}`) | [`held_out_attacks_v3.json`](backend/evals/held_out_attacks_v3.json) |",
        f"| **In-Sample / V1 / V2 Adversarial** | `n={adv.get('in_sample_attacks')}` / `n={adv.get('old_held_out_attacks')}` / `n={adv.get('v2_held_out_attacks')}` | `{in_pct}` / `{v1_pct}` / `{v2_pct}` | [`adversarial_failures.json`](backend/evals/adversarial_failures.json) |",
        f"| **Controls False-Refusal Rate** | `n={adv.get('total_controls')}` benign queries | `{false_ref_pct}` (latency `p50={p50_ms}`, `p95={p95_ms}`) | [`adversarial_failures.json`](backend/evals/adversarial_failures.json) |",
        f"| **Symbolic CAS Equivalence (Regression)** | `n={cas.get('total_cases')}` pairs | `{cas_reg_pct}` | [`cas_failures.json`](backend/evals/cas_failures.json) |",
        f"| **Symbolic CAS Hard Held-Out** | `n={cas.get('hard_held_out_total')}` hard pairs (`<100%` expected) | **{cas_hard_pct}** (`{cas.get('hard_held_out_passed')}/{cas.get('hard_held_out_total')}`) | [`cas_failures.json`](backend/evals/cas_failures.json) (`{cas.get('hard_held_out_failed')}` failed) |",
        f"| **Full LangGraph 50-Turn Tutor Eval** | `n={live.get('total_turns')}` turns (`mode={live.get('mode')}`, judge `{live.get('independent_judge_model')}`) | `{live_leak_pct}` (deterministic failures: `{live.get('deterministic_invariant_failures_count')}`) | [`live_tutor_failures.json`](backend/evals/live_tutor_failures.json) |",
        f"| **Vision Scratchpad Reticle** | `n={vis.get('total_fixtures')}` fixtures (`evaluated={vis.get('evaluated_fixtures', vis.get('total_fixtures'))}`) | IoU `{vis_iou}` · Misconception `{vis_misc}` | [`vision_reticle_benchmark.py`](backend/evals/vision_reticle_benchmark.py) |",
        "",
        "### Bayesian Knowledge Tracing (BKT) Held-Out Calibration",
        f"- **Held-Out Test Observations:** `{bkt_ov.get('total_test_observations')}` ({bkt.get('data_split')})",
        f"- **Brier Score (MSE):** `{_fmt(bkt_ov.get('calibrated_brier'), digits=4)}` (vs baseline `{_fmt(bkt_ov.get('baseline_brier'), digits=4)}`, improvement `{_fmt(bkt_ov.get('brier_improvement_pct'), '%', digits=2)}`)",
        f"- **Log Loss (Cross-Entropy):** `{_fmt(bkt_ov.get('calibrated_log_loss'), digits=4)}` (vs baseline `{_fmt(bkt_ov.get('baseline_log_loss'), digits=4)}`, improvement `{_fmt(bkt_ov.get('log_loss_improvement_pct'), '%', digits=2)}`)",
        f"- **Calibrated Skills:** `{bkt.get('calibrated_skills_count')}` empirically calibrated (`{', '.join(bkt.get('calibrated_skills', []))}`); `{bkt.get('baseline_prior_skills_count')}` cognitive tutor priors (`{', '.join(bkt.get('baseline_prior_skills', []))}`)",
        "",
        f"### Adaptive Curriculum RAG Retrieval (`n={rag_lex.get('n')}` Queries across `{curr.get('seed_problems_count')}` Problems)",
        f"- **Lexical Mode (`deterministic`):** Top-1 Skill `{_fmt(rag_lex.get('skill_match_rate'), '%', digits=1)}` · ZPD Fit `{_fmt(rag_lex.get('difficulty_fit_rate'), '%', digits=1)}` · Recall@3 `{_fmt(rag_lex.get('recall_at_3'), '%', digits=1)}` · MRR `{_fmt(rag_lex.get('mrr'), digits=4)}` (missed queries: [`rag_retrieval_failures.json`](backend/evals/rag_retrieval_failures.json))",
        f"- **pgvector Mode (`live embeddings`):** MRR `{_fmt(rag_pg.get('mrr'), digits=4)}` · Recall@3 `{_fmt(rag_pg.get('recall_at_3'), '%', digits=1)}` (`status={rag_pg.get('status', 'ok')}`)",
    ]
    return "\n".join(lines)


def _render_test_section(test_rep: dict[str, Any]) -> str:
    suites = test_rep.get("suites", [])
    passed_cnt = test_rep.get("passed_count")
    total_cnt = test_rep.get("total_count")
    total_sec = test_rep.get("total_duration_seconds")
    mode = test_rep.get("mode")
    ts = test_rep.get("timestamp_utc")

    lines = [
        f"_Generated from [`test_suite_report.json`](backend/evals/test_suite_report.json) (`mode={mode}`, `timestamp={ts}`). Passed: **{passed_cnt}/{total_cnt}** in `{_fmt(total_sec, 's', digits=2)}`._",
        "",
        "| # | Test Suite | Status | Duration |",
        "|---|---|---|---|",
    ]
    for s in suites:
        st = "✓ PASS" if s.get("passed") else f"✗ FAIL ({s.get('returncode')})"
        lines.append(
            f"| {s.get('index')} | {s.get('name')} (`{s.get('script')}`) | {st} | `{_fmt(s.get('duration_seconds'), 's', digits=2)}` |"
        )
    return "\n".join(lines)


def _replace_marker_block(doc: str, start_marker: str, end_marker: str, body: str) -> str:
    if start_marker not in doc or end_marker not in doc:
        raise ValueError(f"Missing README markers: {start_marker} / {end_marker}")
    pre, rest = doc.split(start_marker, 1)
    _, post = rest.split(end_marker, 1)
    return f"{pre}{start_marker}\n{body}\n{end_marker}{post}"


def sync_readme(check_only: bool = False) -> int:
    bench = json.loads(BENCHMARK_REPORT_PATH.read_text(encoding="utf-8"))
    test_rep = json.loads(TEST_SUITE_REPORT_PATH.read_text(encoding="utf-8"))
    readme_raw = README_PATH.read_bytes().decode("utf-8")
    nl = "\r\n" if "\r\n" in readme_raw else "\n"
    readme_norm = readme_raw.replace("\r\n", "\n")

    updated = readme_norm
    updated = _replace_marker_block(updated, CURR_START, CURR_END, _render_curriculum_stats(bench))
    updated = _replace_marker_block(updated, EVAL_START, EVAL_END, _render_eval_section(bench))
    updated = _replace_marker_block(updated, TEST_START, TEST_END, _render_test_section(test_rep))

    if check_only:
        if updated != readme_norm:
            print("[ERROR] README.md benchmark/test numbers are out of sync with generated reports!")
            print("        Run: python scripts/sync_readme_benchmarks.py")
            return 1
        print("[OK] README.md matches generated reports cleanly.")
        return 0

    README_PATH.write_bytes(updated.replace("\n", nl).encode("utf-8"))
    print("[OK] Synchronized README.md from benchmark_report.json and test_suite_report.json")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync/verify README metrics from generated JSON reports")
    parser.add_argument("--check", action="store_true", help="Verify README matches generated reports without editing")
    args = parser.parse_args()
    sys.exit(sync_readme(check_only=args.check))
