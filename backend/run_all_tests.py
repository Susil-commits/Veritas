"""
Veritas Master Test Runner — Runs all verified automated test suites.
Produces a crisp terminal output designed for Demo Day screen recording.
"""
import os
import shutil
import sys
import subprocess
import tempfile
import time
from pathlib import Path

if sys.platform == "win32":
    try:
        getattr(sys.stdout, "reconfigure", lambda **_: None)(encoding="utf-8")
        getattr(sys.stderr, "reconfigure", lambda **_: None)(encoding="utf-8")
    except Exception:
        pass

BACKEND_DIR = Path(__file__).resolve().parent

TEST_SCRIPTS = [
    ("test_startup_smoke.py", "FastAPI Lifespan & LangGraph State Machine Smoke Test"),
    ("test_auth_p0_parent_isolation.py", "Parent Role Authorization & Isolation (P0)"),
    ("test_math_evaluator.py", "Deterministic Math Evaluator & Intent Parsing"),
    ("test_problem_turn_tracking.py", "Problem Turn Tracking & Attempt Isolation"),
    ("test_session_persistence.py", "Day-3 Resiliency & Session Persistence"),
    ("test_production_rls.py", "Production RLS & Credential Isolation"),
    ("test_safety.py", "Platform Safety & Socratic Guardrails"),
    ("test_auth_and_rag.py", "Student Scoping, Rate Limiting & RAG Retrieval"),
    ("test_parent_child_flow.py", "Parent-Child Architecture & Inactivity Alerts"),
    ("test_neo.py", "Neo AI Platform Assistant & Guardrails"),
    ("test_misconception_and_alerts.py", "Misconception State & Parent Alert Integration"),
    ("test_session_and_score_fixes.py", "Session Resumption & Score Protection"),
    ("test_game_progress_persistence.py", "Math Arcade Games & Relogin Persistence"),
    ("test_langgraph_routing.py", "LangGraph Hybrid Pipeline & Routing Paths"),
    ("test_evals_and_cognitive_dag.py", "Offline Evaluation & Cognitive DAG Benchmark Suite"),
    ("test_enterprise_security_and_resilience.py", "Enterprise AI Security & Resilience Gateway"),
    ("test_enterprise_routes.py", "Enterprise District & Audit Log API Endpoints"),
    ("test_harness_and_context.py", "Context Engineering & Pedagogical Harness Invariants"),
    ("test_mcp_routes.py", "Model Context Protocol (MCP) JSON-RPC & SSE Server"),
    ("test_upgrades_arcade_streak_genai.py", "Google GenAI Adapter, Authoritative Arcade & Activity Streaks"),
]

def main():
    live_llm = "--live-llm" in sys.argv
    test_env = dict(os.environ)
    existing_pp = test_env.get("PYTHONPATH", "")
    test_env["PYTHONPATH"] = f"{BACKEND_DIR.parent}{os.pathsep}{BACKEND_DIR}" + (f"{os.pathsep}{existing_pp}" if existing_pp else "")
    if not live_llm:
        test_env["VERITAS_TEST_MODE"] = "true"
        test_env["VERITAS_MOCK_LLM"] = "true"

    created_tmp_data = None
    if not test_env.get("VERITAS_DATA_DIR"):
        created_tmp_data = tempfile.mkdtemp(prefix="veritas_runner_data_")
        test_env["VERITAS_DATA_DIR"] = created_tmp_data

    print("=" * 76)
    print("   VERITAS AI SOCRATIC TUTOR — AUTOMATED VALIDATION SUITE")
    if not live_llm:
        print("   ⚡ Mode: ZERO-CREDIT MOCK (0 Gemini API credits consumed)")
    else:
        print("   ⚠️ Mode: LIVE GEMINI LLM (consumes live API credits)")
    print("=" * 76)
    start_time = time.time()
    results = []

    for script, name in TEST_SCRIPTS:
        print(f"\n▶ Running {name} ({script})...")
        t0 = time.time()
        res = subprocess.run([sys.executable, script], cwd=str(BACKEND_DIR), env=test_env)
        elapsed = time.time() - t0
        passed = (res.returncode == 0)
        results.append({
            "script": script,
            "name": name,
            "passed": passed,
            "duration": elapsed,
            "returncode": res.returncode,
        })
        if passed:
            print(f"  ✓ {name} passed in {elapsed:.2f}s")
        else:
            print(f"  ✗ {name} failed with exit code {res.returncode} in {elapsed:.2f}s")

    if created_tmp_data:
        shutil.rmtree(created_tmp_data, ignore_errors=True)
    total_time = time.time() - start_time
    passed_count = sum(1 for r in results if r["passed"])
    total_count = len(TEST_SCRIPTS)
    width = 76

    import datetime
    import json
    test_report_path = BACKEND_DIR / "evals" / "test_suite_report.json"
    test_report_payload = {
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "mode": "live" if live_llm else "mock",
        "passed_count": passed_count,
        "total_count": total_count,
        "total_duration_seconds": round(total_time, 2),
        "all_passed": passed_count == total_count,
        "suites": [
            {
                "index": i,
                "script": r["script"],
                "name": r["name"],
                "passed": r["passed"],
                "duration_seconds": round(r["duration"], 2),
                "returncode": r["returncode"],
            }
            for i, r in enumerate(results, 1)
        ],
    }
    test_report_path.write_text(json.dumps(test_report_payload, indent=2) + "\n", encoding="utf-8")

    print("\n" + "=" * width)
    print("APPLICATION TEST EXECUTION SUMMARY".center(width))
    print("=" * width)
    print(f" {'#':<2} | {'TEST SUITE':<47} | {'STATUS':<10} | {'TIME':>7}")
    print("-" * width)
    for i, r in enumerate(results, 1):
        status_str = "✓ PASS" if r["passed"] else f"✗ FAIL ({r['returncode']})"
        print(f" {i:<2} | {r['name']:<47} | {status_str:<10} | {r['duration']:>6.2f}s")
    print("-" * width)

    if passed_count == total_count:
        print(f"  ALL {passed_count}/{total_count} TEST SUITES PASSED IN {total_time:.2f}s!")
        print(f"  STATUS: ALL {total_count} APPLICATION TEST SUITES PASSED")
        print("=" * width + "\n")
        sys.exit(0)
    else:
        failed_count = total_count - passed_count
        print(f"  {passed_count}/{total_count} PASSED, {failed_count}/{total_count} FAILED IN {total_time:.2f}s")
        print("  STATUS: ATTENTION REQUIRED — SOME TEST SUITES FAILED")
        print("=" * width + "\n")
        sys.exit(1)

if __name__ == "__main__":
    main()
