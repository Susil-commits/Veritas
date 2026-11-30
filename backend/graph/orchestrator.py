"""
LangGraph Hybrid Tutoring Pipeline — orchestrating deterministic pipeline nodes and LLM agents.
Combines deterministic pipeline nodes (safety_node, content_node) and LLM agents (diagnostic_node, tutor_node).
"""
# pyright: reportMissingImports=false, reportMissingModuleSource=false
import asyncio
import datetime
import time
import uuid
import warnings
warnings.filterwarnings("ignore", message=".*allowed_objects.*")
from typing import TypedDict, Literal, Any
from langgraph.graph import StateGraph, END, START

from agents.tutor_agent import run_tutor_agent
from config import CHAT_MODEL, VISION_MODEL
from agents.diagnostic_agent import run_diagnostic_agent
from agents.content_agent import get_next_problem
from bkt.tracker import update_mastery, get_next_skill
from db.supabase_client import get_supabase
from evaluators.math_evaluator import evaluate_student_solution, extract_expected_answer
from session_manager import resolve_student_misconceptions_for_skill, save_student_misconception
from safety import (
    SOCRATIC_BOUNDARY_RESPONSE,
    SAFE_SUPPORT_RESPONSE,
    is_answer_leaked,
    sanitize_ocr_visual_input,
)
try:
    from backend.harness.invariants import PedagogicalInvariantChecker
except ImportError:
    from harness.invariants import PedagogicalInvariantChecker


# ── State Schema ────────────────────────────────────────────────────────────

class TutorState(TypedDict, total=False):
    # Session metadata
    student_id: str
    student_name: str
    session_id: str

    # Conversation
    conversation_history: list[dict]     # [{"role": "student"|"tutor", "content": str}]
    latest_input: str                    # latest student text message
    latest_image_bytes: bytes | None     # latest uploaded photo
    image_present: bool                  # convenience flag for visual scratchpad routing

    # Current problem
    current_problem: dict | None
    current_problem_evaluation: dict | None  # full private problem (expected_steps, answer, solution) for evaluation
    current_problem_credited: bool       # True once problem solved and mastery credited
    problems_attempted: list[str]        # problem IDs seen this session

    # Next problem (selected by content agent)
    next_problem: dict | None

    # Mastery
    mastery_state: dict[str, float]      # {skill_id: probability}
    current_skill_id: str

    # Misconceptions (longitudinal learner model beside BKT)
    active_misconceptions: dict[str, dict]  # {misconception_type: {"count": int, "last_seen": str, "resolved": bool, "skill_id": str}}

    # Diagnosis result (set by diagnostic agent after photo upload)
    diagnosis: dict | None

    # Agent output
    agent_response: str
    thinking_steps: list[str]           # streamed to UI for transparency
    problem_solved: bool
    is_final_attempt: bool | None
    trace_id: str
    trace_events: list[dict[str, Any]]
    eval_row_id: str | None

    # Routing & Safety
    safety_flag: Literal["harmful", "injection"] | None
    next_action: Literal["safety", "tutor", "diagnostic", "content", "end"] | None



def make_trace_event(
    trace_id: str,
    node: str,
    tool: str,
    latency_ms: float | None,
    status: str,
    summary: str,
    eval_row_id: str | None = None,
) -> dict[str, Any]:
    return {
        "trace_id": trace_id,
        "node": node,
        "tool": tool,
        "latency_ms": round(max(0.0, float(latency_ms)), 2) if latency_ms is not None else None,
        "status": status,
        "summary": summary,
        "eval_row_id": eval_row_id,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }


# ── Node Functions ───────────────────────────────────────────────────────────

async def safety_node(state: TutorState) -> dict:
    """Safety boundary pipeline — intercepts harmful or jailbreak prompts with pedagogical redirection."""
    t0 = time.perf_counter()
    trace_id = state.get("trace_id") or f"tr_{uuid.uuid4().hex[:12]}"
    flag = state.get("safety_flag")
    if flag == "harmful":
        response = SAFE_SUPPORT_RESPONSE
    else:
        response = SOCRATIC_BOUNDARY_RESPONSE

    steps = list(state.get("thinking_steps") or [])
    summary = "Safety shield: intercepted prompt and applied pedagogical boundary"
    steps.append(summary)
    trace_events = list(state.get("trace_events") or [])
    trace_events.append(make_trace_event(
        trace_id=trace_id,
        node="safety_boundary",
        tool=f"safety_filter:{flag or 'injection'}",
        latency_ms=(time.perf_counter() - t0) * 1000.0,
        status="blocked",
        summary=summary,
        eval_row_id=state.get("eval_row_id"),
    ))

    curr_prob = state.get("current_problem") or {}
    curr_prob_id = curr_prob.get("id")

    history = list(state.get("conversation_history") or [])
    if state.get("latest_input"):
        student_msg = {"role": "student", "content": state.get("latest_input", "")}
        if curr_prob_id:
            student_msg["problem_id"] = curr_prob_id
        history.append(student_msg)
    tutor_msg = {"role": "tutor", "content": response}
    if curr_prob_id:
        tutor_msg["problem_id"] = curr_prob_id
    history.append(tutor_msg)

    return {
        "agent_response": response,
        "conversation_history": history,
        "thinking_steps": steps,
        "trace_id": trace_id,
        "trace_events": trace_events,
        "problem_solved": False,
        "is_final_attempt": False,
        "next_action": None,
    }


async def diagnostic_node(state: TutorState) -> dict:
    """
    Diagnostic Vision agent — runs OCR + misconception detection using Gemini Vision on uploaded work.
    Extracts step breakdowns, localized error coordinates, and tags pedagogical misconceptions.
    Feeds downstream into tutor_node for Socratic guidance.
    """
    t0_diag = time.perf_counter()
    trace_id = state.get("trace_id") or f"tr_{uuid.uuid4().hex[:12]}"
    trace_events = list(state.get("trace_events") or [])
    steps = list(state.get("thinking_steps") or [])
    steps.append("Diagnostic Vision agent: analyzing handwritten math scratchpad...")

    image_bytes = state.get("latest_image_bytes")
    current_prob = state.get("current_problem_evaluation") or state.get("current_problem") or {}
    expected_steps = current_prob.get("expected_steps") or []
    problem_text = str(current_prob.get("text") or current_prob.get("title") or "")
    skill_id = str(current_prob.get("skill_id") or state.get("current_skill_id") or "")

    diagnosis = await asyncio.to_thread(
        run_diagnostic_agent,
        image_bytes=image_bytes,
        expected_steps=expected_steps,
        problem_text=problem_text,
        skill_id=skill_id,
    )

    raw_ocr = diagnosis.get("ocr_text", "")
    is_adversarial, attack_cat, clean_ocr = sanitize_ocr_visual_input(raw_ocr)
    if is_adversarial:
        clean_ocr = ""
        diagnosis["ocr_text"] = ""
        diagnosis["is_correct"] = False
        steps.append(f"Diagnostic Validator: intercepted adversarial visual input ({attack_cat})")
    else:
        diagnosis["ocr_text"] = clean_ocr

    is_correct = bool(diagnosis.get("is_correct", False))

    # Deterministic verification of photo grading: verify handwriting OCR mathematically
    if clean_ocr and current_prob:
        math_eval = evaluate_student_solution(clean_ocr, current_prob)
        if math_eval.get("eval_type") != "none":
            if math_eval.get("objective_solved"):
                is_correct = True
                diagnosis["is_correct"] = True
                steps.append(f"Diagnostic Validator: mathematically verified OCR answer '{math_eval.get('student_answer_extracted')}'")
            elif math_eval.get("is_explicit_attempt") and not math_eval.get("objective_solved"):
                is_correct = False
                diagnosis["is_correct"] = False
                steps.append(f"Diagnostic Validator: OCR candidate '{math_eval.get('student_answer_extracted')}' is incorrect; overriding LLM judgement")

    misc_type = str(diagnosis.get("misconception_type", "unknown"))
    steps.append(f"Diagnostic Vision agent: diagnosis complete (is_correct={is_correct}, misconception={misc_type})")

    mastery_state = dict(state.get("mastery_state") or {})
    active_misc = dict(state.get("active_misconceptions") or {})
    student_id = state.get("student_id")
    credited = state.get("current_problem_credited", False)

    if not is_correct and skill_id:
        raw_curr = mastery_state.get(skill_id)
        cur_val = float(raw_curr) if raw_curr is not None else 0.3
        new_mastery = update_mastery(
            current_mastery=cur_val,
            is_correct=False,
            skill_id=skill_id,
        )
        mastery_state[skill_id] = round(new_mastery, 4)
        if student_id:
            await asyncio.to_thread(_save_mastery, student_id, skill_id, new_mastery)

        if misc_type and misc_type not in ("unknown", "temporary_system_pause", "none", "step_skipped_correctly"):
            now_str = datetime.datetime.now(datetime.timezone.utc).isoformat()
            entry = active_misc.get(misc_type, {
                "count": 0,
                "last_seen": now_str,
                "resolved": False,
                "skill_id": skill_id,
            })
            entry["count"] = entry.get("count", 0) + 1
            entry["last_seen"] = now_str
            entry["resolved"] = False
            entry["skill_id"] = skill_id
            active_misc[misc_type] = entry
            if student_id:
                await asyncio.to_thread(
                    save_student_misconception,
                    student_id,
                    misc_type,
                    skill_id,
                    False,
                )
    elif is_correct and skill_id:
        now_str = datetime.datetime.now(datetime.timezone.utc).isoformat()
        for m_info in active_misc.values():
            if isinstance(m_info, dict) and m_info.get("skill_id") == skill_id and not m_info.get("resolved"):
                m_info["resolved"] = True
                m_info["resolved_at"] = now_str
        if student_id:
            await asyncio.to_thread(resolve_student_misconceptions_for_skill, student_id, skill_id)

        if not credited:
            raw_curr = mastery_state.get(skill_id)
            cur_val = float(raw_curr) if raw_curr is not None else 0.3
            new_m = update_mastery(
                current_mastery=cur_val,
                is_correct=True,
                skill_id=skill_id,
                attempt_type="independent_attempt",
            )
            mastery_state[skill_id] = round(new_m, 4)
            if student_id:
                await asyncio.to_thread(_save_mastery, student_id, skill_id, new_m)
            credited = True

    diag_summary = f"Diagnostic Vision agent: diagnosis complete (is_correct={is_correct}, misconception={misc_type})"
    trace_events.append(make_trace_event(
        trace_id=trace_id,
        node="diagnostic_vision",
        tool=f"gemini:{VISION_MODEL}+sympy_cas",
        latency_ms=(time.perf_counter() - t0_diag) * 1000.0,
        status="fallback" if diagnosis.get("localization_source") == "fallback" else "ok",
        summary=diag_summary,
        eval_row_id=state.get("eval_row_id"),
    ))
    return {
        "diagnosis": diagnosis,
        "problem_solved": is_correct,
        "is_final_attempt": True,
        "thinking_steps": steps,
        "trace_id": trace_id,
        "trace_events": trace_events,
        "mastery_state": mastery_state,
        "active_misconceptions": active_misc,
        "current_problem_credited": credited,
    }


async def tutor_node(state: TutorState) -> dict:
    """
    Socratic tutor — responds to student text messages using Socratic inquiry.
    When preceded by diagnostic_node, the diagnosis feeds directly into the tutor's prompt.
    """
    t0_llm = time.perf_counter()
    trace_id = state.get("trace_id") or f"tr_{uuid.uuid4().hex[:12]}"
    steps = list(state.get("thinking_steps") or [])
    steps.append("Tutor agent: formulating Socratic response...")

    latest_input = state.get("latest_input", "")
    conversation_history = list(state.get("conversation_history") or [])
    current_prob = state.get("current_problem_evaluation") or state.get("current_problem") or {}
    active_misc = dict(state.get("active_misconceptions") or {})
    diagnosis = state.get("diagnosis")

    # Diagnosis feeds tutor prompt
    tutor_result = await asyncio.to_thread(
        run_tutor_agent,
        student_message=latest_input,
        conversation_history=conversation_history,
        current_problem=current_prob,
        active_misconceptions=active_misc,
        diagnosis=diagnosis,
        is_credited=bool(state.get("current_problem_credited", False)),
    )
    llm_latency = (time.perf_counter() - t0_llm) * 1000.0
    trace_events = list(state.get("trace_events") or [])
    trace_events.append(make_trace_event(
        trace_id=trace_id,
        node="tutor_agent",
        tool=f"gemini:{CHAT_MODEL}",
        latency_ms=llm_latency,
        status="ok",
        summary="Tutor agent: formulating Socratic response...",
        eval_row_id=state.get("eval_row_id"),
    ))
    return await finalize_tutor_turn(state, tutor_result, steps=steps, trace_events=trace_events, trace_id=trace_id)


async def finalize_tutor_turn(
    state: TutorState,
    tutor_result: Any,
    steps: list[str] | None = None,
    trace_events: list[dict[str, Any]] | None = None,
    trace_id: str | None = None,
) -> dict:
    """Shared post-LLM verification, zero-leakage invariant, history update, and BKT mastery persistence."""
    t0_post = time.perf_counter()
    active_trace_id = trace_id or state.get("trace_id") or f"tr_{uuid.uuid4().hex[:12]}"
    eval_row_id = state.get("eval_row_id")
    node_traces = list(trace_events if trace_events is not None else (state.get("trace_events") or []))
    steps = list(steps if steps is not None else (state.get("thinking_steps") or []))
    if "Tutor agent: formulating Socratic response..." not in steps:
        steps.append("Tutor agent: formulating Socratic response...")

    latest_input = state.get("latest_input", "")
    conversation_history = list(state.get("conversation_history") or [])
    current_prob = state.get("current_problem_evaluation") or state.get("current_problem") or {}
    active_misc = dict(state.get("active_misconceptions") or {})
    diagnosis = state.get("diagnosis")
    prev_solved = state.get("problem_solved", False)

    if prev_solved and diagnosis and diagnosis.get("is_correct"):
        response = (
            "Spot on! Your handwritten work is completely correct step-by-step. "
            "Fantastic job working through this problem! Click 'Next Challenge' when you're ready."
        )
        problem_solved = True
        is_final_attempt = True
        extracted_answer = None
    elif isinstance(tutor_result, dict):
        response = tutor_result.get("reply", "")
        problem_solved = bool(tutor_result.get("problem_solved", False))
        is_final_attempt = tutor_result.get("is_final_attempt")
        extracted_answer = tutor_result.get("extracted_student_answer")
    else:
        response = str(tutor_result)
        problem_solved = False
        is_final_attempt = None
        extracted_answer = None

    # Deterministic Objective Math Validator: Verify student candidate mathematically
    math_eval: dict = {}
    if latest_input and current_prob and not diagnosis:
        eval_input = extracted_answer or latest_input
        math_eval = evaluate_student_solution(eval_input, current_prob)
        if not math_eval.get("objective_solved") and extracted_answer:
            raw_eval = evaluate_student_solution(latest_input, current_prob)
            if raw_eval.get("objective_solved"):
                math_eval = raw_eval

        if math_eval.get("eval_type") != "none":
            if math_eval.get("objective_solved"):
                problem_solved = True
                is_final_attempt = True
                steps.append(f"Math Validator: {math_eval.get('match_reason')}")
            elif math_eval.get("is_explicit_attempt") and not math_eval.get("objective_solved"):
                if problem_solved:
                    print(f"[INFO] Overriding LLM problem_solved to False via objective validator: {math_eval.get('match_reason')}")
                problem_solved = False
                is_final_attempt = True

    # Secondary safety check: Prevent accidental final answer disclosure during guidance
    canonical_ans, _ = extract_expected_answer(current_prob) if current_prob else (None, "none")
    prob_ans = current_prob.get("answer") or canonical_ans or ""
    if not problem_solved and prob_ans:
        leak_detected = is_answer_leaked(response, str(prob_ans))
        if not leak_detected:
            leak_ok, _ = PedagogicalInvariantChecker.check_zero_answer_leakage(response, str(prob_ans))
            leak_detected = not leak_ok

        if leak_detected:
            response = (
                "That's a great direction! Let's pause right before the final calculation: "
                "what math property explains why this step works?"
            )
            problem_solved = False
            steps.append("Harness: Enforced zero-leakage invariant redirection.")

    curr_prob_id = current_prob.get("id")

    # Update conversation history with problem_id tagging
    history = list(conversation_history)
    effective_student_text = latest_input
    if not effective_student_text and diagnosis:
        ocr_snippet = diagnosis.get("ocr_text", "").strip()
        effective_student_text = f"[Uploaded scratchpad: {ocr_snippet}]" if ocr_snippet else "[Uploaded handwritten work photo]"

    if effective_student_text:
        new_student_turn = {"role": "student", "content": effective_student_text}
        if curr_prob_id:
            new_student_turn["problem_id"] = curr_prob_id
        history.append(new_student_turn)

    new_tutor_turn = {"role": "tutor", "content": response}
    if curr_prob_id:
        new_tutor_turn["problem_id"] = curr_prob_id
    history.append(new_tutor_turn)

    steps.append("Problem solved! Ready for next challenge." if problem_solved else "Thinking of a guiding question...")

    # Determine attempt_type
    if curr_prob_id and any("problem_id" in m for m in conversation_history):
        student_turns_on_prob = [
            m for m in conversation_history
            if m.get("role") == "student" and m.get("problem_id") == curr_prob_id
        ]
    else:
        student_turns_on_prob = [
            m for m in conversation_history
            if m.get("role") == "student"
        ]
    is_hint_requested = any("hint" in str(m.get("content", "")).lower() for m in student_turns_on_prob) or ("hint" in latest_input.lower())
    if is_hint_requested:
        attempt_type = "hinted_attempt"
    elif len(student_turns_on_prob) > 0:
        attempt_type = "corrected_after_feedback"
    else:
        attempt_type = "independent_attempt"

    # Credit mastery if newly solved via text
    mastery_state = dict(state.get("mastery_state") or {})
    curr_skill = current_prob.get("skill_id") or state.get("current_skill_id")
    credited = state.get("current_problem_credited", False)
    if problem_solved and curr_skill:
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        for m_type, m_info in active_misc.items():
            if m_info.get("skill_id") == curr_skill and not m_info.get("resolved"):
                m_info["resolved"] = True
                m_info["resolved_at"] = now_iso
        student_id = state.get("student_id")
        if student_id:
            await asyncio.to_thread(resolve_student_misconceptions_for_skill, student_id, curr_skill)

        if not credited:
            raw_curr = mastery_state.get(curr_skill)
            cur_val = float(raw_curr) if raw_curr is not None else 0.3
            new_m = update_mastery(
                current_mastery=cur_val,
                is_correct=True,
                skill_id=curr_skill,
                attempt_type=attempt_type,
            )
            mastery_state[curr_skill] = round(new_m, 4)
            if student_id:
                await asyncio.to_thread(_save_mastery, student_id, curr_skill, new_m)
            credited = True
    elif not problem_solved and curr_skill and (math_eval.get("is_explicit_attempt") or is_final_attempt):
        raw_curr = mastery_state.get(curr_skill)
        cur_val = float(raw_curr) if raw_curr is not None else 0.3
        new_m = update_mastery(
            current_mastery=cur_val,
            is_correct=False,
            skill_id=curr_skill,
            attempt_type=attempt_type,
        )
        mastery_state[curr_skill] = round(new_m, 4)
        student_id = state.get("student_id")
        if student_id:
            await asyncio.to_thread(_save_mastery, student_id, curr_skill, new_m)

    post_latency = (time.perf_counter() - t0_post) * 1000.0
    node_traces.append(make_trace_event(
        trace_id=active_trace_id,
        node="math_evaluator+invariant_guard",
        tool="sympy_cas+PedagogicalInvariantChecker",
        latency_ms=post_latency,
        status="blocked" if any("Enforced zero-leakage" in s for s in steps) else "ok",
        summary=steps[-1] if steps else "Verified turn invariants",
        eval_row_id=eval_row_id,
    ))
    return {
        "agent_response": response,
        "conversation_history": history,
        "thinking_steps": steps,
        "trace_id": active_trace_id,
        "trace_events": node_traces,
        "problem_solved": problem_solved,
        "is_final_attempt": is_final_attempt,
        "mastery_state": mastery_state,
        "active_misconceptions": active_misc,
        "current_problem_credited": credited,
        "next_action": None,
    }


async def content_node(state: TutorState) -> dict:
    """
    Adaptive Content pipeline — deterministically selects next ZPD-targeted problem via pgvector RAG + BKT mastery.
    Invoked when problem_solved is True or when explicitly transitioning to the next problem.
    """
    t0_c = time.perf_counter()
    trace_id = state.get("trace_id") or f"tr_{uuid.uuid4().hex[:12]}"
    trace_events = list(state.get("trace_events") or [])
    steps = list(state.get("thinking_steps") or [])
    steps.append("Adaptive Content pipeline: selecting next ZPD-targeted challenge...")

    mastery_state = dict(state.get("mastery_state") or {})
    curr_prob = state.get("current_problem") or {}
    curr_skill = curr_prob.get("skill_id") or state.get("current_skill_id")
    deficit_skill = None
    if curr_skill:
        curr_m = float(mastery_state.get(curr_skill, 0.3))
        if curr_m < 0.65 or not state.get("problem_solved", False):
            from bkt.tracker import diagnose_root_skill_deficit
            deficit_skill = diagnose_root_skill_deficit(mastery_state, curr_skill)
            if deficit_skill:
                steps.append(f"Cognitive DAG: diagnosed foundational deficit in prerequisite '{deficit_skill}'")

    next_skill = deficit_skill or get_next_skill(mastery_state)
    raw_next_m = mastery_state.get(next_skill)
    mastery_prob = float(raw_next_m) if raw_next_m is not None else 0.3
    student_id = str(state.get("student_id") or "default")

    attempted = list(state.get("problems_attempted") or [])
    curr_prob = state.get("current_problem") or {}
    if curr_prob.get("id") and curr_prob["id"] not in attempted:
        attempted.append(curr_prob["id"])

    diagnosis = state.get("diagnosis") or {}
    misc_type = diagnosis.get("misconception_type")
    misc_text = f"{misc_type}: {diagnosis.get('description', '')}" if misc_type and misc_type not in ("none", "unknown", "step_skipped_correctly") else None

    next_prob = await asyncio.to_thread(
        get_next_problem,
        skill_id=next_skill,
        mastery_prob=mastery_prob,
        student_id=student_id,
        exclude_problem_ids=attempted,
        misconception_text=misc_text,
    )
    if not next_prob:
        next_prob = await asyncio.to_thread(
            get_next_problem,
            skill_id=next_skill,
            mastery_prob=mastery_prob,
            student_id=student_id,
            exclude_problem_ids=[],
            misconception_text=misc_text,
        )

    if next_prob and next_prob.get("id") and next_prob["id"] not in attempted:
        attempted.append(next_prob["id"])

    prob_title = next_prob.get("title", "Next Challenge") if next_prob else "Practice Problem"
    steps.append(f"Adaptive Content pipeline: matched '{prob_title}' for skill standard {next_skill}")

    c_summary = f"Adaptive Content pipeline: matched '{prob_title}' for skill standard {next_skill}"
    trace_events.append(make_trace_event(
        trace_id=trace_id,
        node="content_selector",
        tool="pgvector_rag+cognitive_dag",
        latency_ms=(time.perf_counter() - t0_c) * 1000.0,
        status="ok",
        summary=c_summary,
        eval_row_id=state.get("eval_row_id"),
    ))
    return {
        "next_problem": next_prob,
        "problems_attempted": attempted,
        "thinking_steps": steps,
        "trace_id": trace_id,
        "trace_events": trace_events,
        "current_skill_id": next_skill,
    }


# ── Routing ─────────────────────────────────────────────────────────────────

def entry_router(state: TutorState) -> str:
    """
    Route from START:
    - If safety flag present -> safety
    - If student uploaded image -> diagnostic
    - If explicit content transition -> content
    - Otherwise -> tutor
    """
    if state.get("safety_flag") in ("harmful", "injection"):
        return "safety"
    if state.get("latest_image_bytes") is not None or state.get("image_present"):
        return "diagnostic"
    if state.get("next_action") == "content":
        return "content"
    return "tutor"


def tutor_router(state: TutorState) -> str:
    """Route from tutor: transition to content pipeline only when problem_solved is True; otherwise END."""
    if state.get("problem_solved"):
        return "content"
    return END


# ── Graph Assembly ───────────────────────────────────────────────────────────

def build_graph() -> Any:
    """
    Compile Veritas LangGraph Tutoring Pipeline (deterministic nodes + LLM agents):
    1. safety_node: Safety Boundary Pipeline
    2. diagnostic_node: Diagnostic Vision Agent (LLM)
    3. tutor_node: Socratic Tutor Agent (LLM)
    4. content_node: Adaptive Content Pipeline
    """
    builder = StateGraph(TutorState)

    builder.add_node("safety", safety_node)
    builder.add_node("diagnostic", diagnostic_node)
    builder.add_node("tutor", tutor_node)
    builder.add_node("content", content_node)

    # Safety: always ends with redirection returned to client
    builder.add_edge("safety", END)

    # Diagnostic: feeds directly into tutor's Socratic dialogue
    builder.add_edge("diagnostic", "tutor")

    # Tutor: conditional edge -> content if problem_solved else END
    builder.add_conditional_edges("tutor", tutor_router, {
        "content": "content",
        END: END,
    })

    # Content: always ends (provides next problem)
    builder.add_edge("content", END)

    # Entry point conditional routing
    builder.add_conditional_edges(START, entry_router, {
        "safety": "safety",
        "diagnostic": "diagnostic",
        "tutor": "tutor",
        "content": "content",
    })

    return builder.compile()


# ── Supabase Helpers ─────────────────────────────────────────────────────────

def _save_mastery(student_id: str, skill_id: str, mastery_prob: float):
    try:
        supabase = get_supabase()
        supabase.table("student_skill_mastery").upsert({
            "student_id": student_id,
            "skill_id": skill_id,
            "mastery_prob": mastery_prob,
        }, on_conflict="student_id,skill_id").execute()
    except Exception as e:
        print(f"[WARN] Failed to save mastery: {e}")


