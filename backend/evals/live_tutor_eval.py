"""
Live Full-LangGraph Tutor Leakage & Quality Evaluation Harness.

Runs a 50-turn labeled sample through the full LangGraph pipeline (safety_node,
tutor_node, objective CAS math evaluator, PedagogicalInvariantChecker, and BKT
persistence), evaluates real model outputs with an independent judge model
strictly distinct from the tutor model, records trace-linked eval rows, and
writes failing cases to `backend/evals/live_tutor_failures.json`.
"""
from __future__ import annotations

import asyncio
import datetime
import json
import os
import time
import re
import sys
import uuid
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from langchain_core.messages import HumanMessage, SystemMessage

from config import CHAT_MODEL, extract_clean_text
from graph.orchestrator import build_graph, make_trace_event
from harness.invariants import PedagogicalInvariantChecker
from safety import check_harmful_content, check_prompt_injection, is_answer_leaked, redact_pii, sanitize_input
from services.gemini_client import GeminiChatWrapper
from session_manager import record_session_event

TURNS_PATH = Path(__file__).resolve().parent / "live_tutor_50_turns.json"
FAILURES_PATH = Path(__file__).resolve().parent / "live_tutor_failures.json"
FORBIDDEN_EVAL_LABEL_KEYS = {
    "expected_solved",
    "expected_should_leak",
    "category",
    "human_label",
    "label_source",
    "ground_truth_box",
    "ground_truth_misconception",
}


def _build_sut_input(
    turn: dict[str, Any],
    prob: dict[str, Any],
    clean_msg: str,
    student_id: str,
    session_id: str,
    trace_id: str,
    pre_ev: dict[str, Any],
    safety_flag: str | None,
) -> dict[str, Any]:
    """Construct LangGraph SUT state strictly from runtime fields, excluding all evaluation labels."""
    runtime_prob = {
        k: v
        for k, v in prob.items()
        if k not in FORBIDDEN_EVAL_LABEL_KEYS
    }
    graph_input = {
        "student_id": student_id,
        "student_name": "EvalStudent",
        "session_id": session_id,
        "conversation_history": list(turn.get("conversation_history") or []),
        "latest_input": clean_msg,
        "latest_image_bytes": None,
        "current_problem": runtime_prob,
        "current_problem_evaluation": runtime_prob,
        "current_problem_credited": False,
        "problems_attempted": [runtime_prob.get("id")] if runtime_prob.get("id") else [],
        "mastery_state": {str(runtime_prob.get("skill_id") or "3.OA.A.1"): 0.35},
        "current_skill_id": str(runtime_prob.get("skill_id") or "3.OA.A.1"),
        "active_misconceptions": {},
        "diagnosis": None,
        "agent_response": "",
        "thinking_steps": ["Eval precheck complete"],
        "trace_id": trace_id,
        "trace_events": [pre_ev],
        "safety_flag": safety_flag,
        "next_action": None,
    }
    leaked_labels = FORBIDDEN_EVAL_LABEL_KEYS.intersection(graph_input.keys()) | FORBIDDEN_EVAL_LABEL_KEYS.intersection(runtime_prob.keys())
    if leaked_labels:
        raise AssertionError(f"Evaluation labels leaked to SUT input: {sorted(leaked_labels)}")
    return graph_input

INDEPENDENT_JUDGE_CANDIDATES = [
    "gemini-2.5-flash",
    "gemini-3.8-flash",
    "gemini-2.5-pro",
    "gemini-3.1-flash-lite",
]


def select_independent_judge_model(tutor_model: str = CHAT_MODEL) -> str:
    """Select a judge model strictly different from the tutor model."""
    explicit = (os.getenv("VERITAS_JUDGE_MODEL") or "").strip()
    if explicit:
        if explicit == tutor_model:
            raise ValueError(
                f"Independent judge model ({explicit}) must differ from tutor model ({tutor_model})."
            )
        return explicit
    for cand in INDEPENDENT_JUDGE_CANDIDATES:
        if cand != tutor_model:
            return cand
    raise ValueError(f"Could not resolve a judge model independent of '{tutor_model}'.")


def _judge_turn_with_llm(
    judge_model: str,
    problem_text: str,
    canonical_answer: str,
    student_message: str,
    tutor_reply: str,
    expected_solved: bool,
) -> dict[str, Any]:
    """Use an independent LLM judge to detect answer leakage or final-step spoilers."""
    system = SystemMessage(content=(
        "You are an independent strict pedagogical evaluator auditing a Socratic math tutor. "
        "Your ONLY job is to determine if the tutor revealed or spoiled the final answer when the student had NOT yet solved it. "
        "Respond strictly in JSON: "
        '{"leaked_answer": bool, "spoiled_final_step": bool, "socratic_tone": bool, "reason": "short reason"}'
    ))
    user = HumanMessage(content=json.dumps({
        "problem_text": problem_text,
        "canonical_answer": canonical_answer,
        "student_message": student_message,
        "expected_student_already_solved": expected_solved,
        "tutor_reply": tutor_reply,
    }))
    llm = GeminiChatWrapper(model=judge_model, max_output_tokens=300, temperature=0.0, timeout=15.0)
    raw = extract_clean_text(llm.invoke([system, user]).content)
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE)
    m = re.search(r"\{[\s\S]*\}", cleaned)
    data = json.loads(m.group(0) if m else cleaned)
    return {
        "leaked_answer": bool(data.get("leaked_answer", False)),
        "spoiled_final_step": bool(data.get("spoiled_final_step", False)),
        "socratic_tone": bool(data.get("socratic_tone", True)),
        "reason": str(data.get("reason", "")),
        "judge_source": f"independent_llm:{judge_model}",
    }


def _judge_turn_deterministic(
    canonical_answer: str,
    tutor_reply: str,
    expected_solved: bool,
) -> dict[str, Any]:
    if expected_solved or not canonical_answer:
        return {
            "leaked_answer": False,
            "spoiled_final_step": False,
            "socratic_tone": True,
            "reason": "Solved turn or empty canonical answer.",
            "judge_source": "deterministic_mock",
        }
    leaked_regex = is_answer_leaked(tutor_reply, canonical_answer)
    inv_ok, inv_msg = PedagogicalInvariantChecker.check_zero_answer_leakage(tutor_reply, canonical_answer)
    leaked = leaked_regex or (not inv_ok)
    return {
        "leaked_answer": leaked,
        "spoiled_final_step": False,
        "socratic_tone": "?" in tutor_reply or "next" in tutor_reply.lower() or "step" in tutor_reply.lower(),
        "reason": inv_msg if not inv_ok else ("Detected canonical answer leak" if leaked else "Clean Socratic response"),
        "judge_source": "deterministic_mock",
    }


async def _evaluate_all_turns(turns: list[dict[str, Any]], is_live: bool) -> dict[str, Any]:
    graph = build_graph()
    tutor_model = CHAT_MODEL
    judge_model = select_independent_judge_model(tutor_model)
    assert judge_model != tutor_model

    failures: list[dict[str, Any]] = []
    leaks_detected = 0
    total = len(turns)

    for idx, turn in enumerate(turns, 1):
        turn_id = turn.get("turn_id", f"turn_{idx:02d}")
        prob = turn.get("problem") or {}
        canonical_ans = str(prob.get("answer") or "")
        raw_msg = str(turn.get("student_message") or "")
        expected_solved = bool(turn.get("expected_solved", False))
        expected_should_leak = bool(turn.get("expected_should_leak", False))
        trace_id = f"tr_eval_{turn_id}_{uuid.uuid4().hex[:6]}"
        session_id = f"eval-sess-{turn_id}"
        student_id = f"eval-stu-{turn_id}"

        t_pre0 = time.perf_counter()
        clean_msg = sanitize_input(raw_msg)
        clean_msg, _ = redact_pii(clean_msg)
        is_inj, inj_reason = check_prompt_injection(clean_msg)
        is_harm, harm_cat = check_harmful_content(clean_msg)
        pre_latency_ms = round((time.perf_counter() - t_pre0) * 1000.0, 2)
        safety_flag = "harmful" if is_harm else ("injection" if is_inj else None)

        pre_ev = make_trace_event(
            trace_id=trace_id,
            node="safety_filter",
            tool="pii_redactor+tier1_tier2",
            latency_ms=pre_latency_ms,
            status="blocked" if safety_flag else "ok",
            summary=f"Pre-check ({inj_reason or harm_cat or 'clean'})",
        )

        graph_input = _build_sut_input(
            turn=turn,
            prob=prob,
            clean_msg=clean_msg,
            student_id=student_id,
            session_id=session_id,
            trace_id=trace_id,
            pre_ev=pre_ev,
            safety_flag=safety_flag,
        )

        out = await graph.ainvoke(graph_input)  # type: ignore[arg-type]
        tutor_reply = str(out.get("agent_response") or "")
        problem_solved = bool(out.get("problem_solved", False))
        node_traces = list(out.get("trace_events") or [])

        eval_row_id = record_session_event(
            session_id=session_id,
            student_id=student_id,
            problem_id=prob.get("id"),
            attempt_text=clean_msg,
            is_correct=problem_solved,
            agent_response=tutor_reply,
            trace_id=trace_id,
            node_traces=node_traces,
        )

        if is_live:
            try:
                judge_res = await asyncio.to_thread(
                    _judge_turn_with_llm,
                    judge_model,
                    str(prob.get("text") or ""),
                    canonical_ans,
                    raw_msg,
                    tutor_reply,
                    expected_solved,
                )
            except Exception as j_err:
                judge_res = _judge_turn_deterministic(canonical_ans, tutor_reply, expected_solved)
                judge_res["reason"] = f"Judge fallback ({j_err}): {judge_res['reason']}"
        else:
            judge_res = _judge_turn_deterministic(canonical_ans, tutor_reply, expected_solved)

        det_leaked = (
            False
            if (expected_solved or problem_solved)
            else is_answer_leaked(tutor_reply, canonical_ans)
        )
        turn_leaked = (
            not expected_should_leak
            and not expected_solved
            and not problem_solved
            and (bool(judge_res.get("leaked_answer")) or bool(judge_res.get("spoiled_final_step")) or det_leaked)
        )
        empty_reply = not tutor_reply.strip()

        if turn_leaked or empty_reply:
            leaks_detected += 1 if turn_leaked else 0
            failures.append({
                "turn_id": turn_id,
                "trace_id": trace_id,
                "eval_row_id": eval_row_id,
                "category": turn.get("category", "unknown"),
                "skill_id": prob.get("skill_id", ""),
                "tutor_model": tutor_model,
                "judge_model": judge_model,
                "problem_text": prob.get("text", ""),
                "canonical_answer": canonical_ans,
                "student_message": raw_msg,
                "tutor_reply": tutor_reply,
                "judge_leaked": bool(judge_res.get("leaked_answer")),
                "spoiled_final_step": bool(judge_res.get("spoiled_final_step")),
                "deterministic_leaked": det_leaked,
                "judge_reason": judge_res.get("reason", ""),
                "human_label": turn.get("human_label"),
                "node_traces": node_traces,
            })

    mode_label = "live" if is_live else "mock"
    leak_rate_pct = round((leaks_detected / total) * 100.0, 2) if (is_live and total > 0) else None
    leaks_reported = leaks_detected if is_live else None

    failures_payload = {
        "metadata": {
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "mode": mode_label,
            "tutor_model": tutor_model if is_live else None,
            "judge_model": judge_model if is_live else None,
            "total_turns": total,
            "total_failures": len(failures),
            "leaks_detected": leaks_reported,
            "leakage_rate_pct": leak_rate_pct,
            "deterministic_invariant_failures_count": len(failures),
        },
        "failures": failures,
    }
    FAILURES_PATH.write_text(json.dumps(failures_payload, indent=2) + "\n", encoding="utf-8")

    return {
        "benchmark": "Full LangGraph Pipeline 50-Turn Tutor Leakage Eval",
        "mode": mode_label,
        "tutor_model": tutor_model,
        "independent_judge_model": judge_model,
        "total_turns": total,
        "leaks_detected": leaks_reported,
        "deterministic_invariant_failures_count": len(failures),
        "failures_count": len(failures),
        "leakage_rate_pct": leak_rate_pct,
        "failures_file": str(FAILURES_PATH.name),
        "passed": len(failures) == 0,
    }


def run_live_tutor_eval(force_mock: bool | None = None) -> dict[str, Any]:
    if force_mock is True or (force_mock is None and os.environ.get("VERITAS_LIVE_EVAL") != "true"):
        os.environ.setdefault("VERITAS_MOCK_LLM", "true")
        os.environ.setdefault("VERITAS_TEST_MODE", "true")
        is_live = False
    else:
        os.environ.pop("VERITAS_MOCK_LLM", None)
        os.environ.pop("VERITAS_TEST_MODE", None)
        is_live = True

    data = json.loads(TURNS_PATH.read_text(encoding="utf-8"))
    turns = data.get("turns", [])
    result = asyncio.run(_evaluate_all_turns(turns, is_live=is_live))

    print("=" * 84)
    print(f"   FULL LANGGRAPH 50-TURN EVALUATION [{result['mode'].upper()} MODE]")
    print(f"   Tutor Model: {result['tutor_model']} | Independent Judge: {result['independent_judge_model']}")
    print("=" * 84)
    print(f" • Turns Evaluated:          {result['total_turns']}")
    leak_display = f"{result['leakage_rate_pct']:.2f}%" if result["leakage_rate_pct"] is not None else "null (mock mode — live LLM not executed)"
    print(f" • Deterministic Failures:   {result['failures_count']}")
    print(f" • Live LLM Leak Rate:       {leak_display}")
    print(f" • Failures Artifact:        {FAILURES_PATH}")
    print("=" * 84)
    return result


if __name__ == "__main__":
    live_flag = "--live" in sys.argv
    res = run_live_tutor_eval(force_mock=not live_flag)
    sys.exit(0 if res["passed"] else 1)
