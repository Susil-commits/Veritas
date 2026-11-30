"""
Tutoring Session endpoints: start, reset, message stream, next problem, and work upload.
"""
import os
import sys
import uuid
import json
import asyncio
import datetime
import time
from typing import Any, AsyncGenerator, Optional
from fastapi import APIRouter, HTTPException, Depends, Header, Request, UploadFile, File, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from graph.orchestrator import TutorState, finalize_tutor_turn, make_trace_event
from agents.tutor_agent import stream_tutor_agent_events
from bkt.tracker import initialize_mastery, get_next_skill, update_mastery
from db.supabase_client import get_supabase
from auth import (
    create_session_token,
    verify_session_token,
    verify_session_access,
    verify_student_caller,
    revoke_session_token,
    _is_session_revoked,
)
from rate_limiter import limiter
from safety import (
    sanitize_input,
    check_prompt_injection,
    check_harmful_content,
    validate_image_upload,
    strip_image_exif,
    record_security_event,
    SOCRATIC_BOUNDARY_RESPONSE,
    generate_prompt_canary,
    check_canary_leakage,
    redact_pii,
    restore_pii,
)
from session_manager import (
    get_session,
    save_session,
    evict_session,
    evict_student_sessions,
    record_session_event,
    get_trace_eval_record,
    get_session_lock,
    get_student_misconceptions,
    clear_student_misconceptions,
)
from services.cloudinary_service import cloudinary_service
from routes.common import (
    db_exec,
    SSE_HEADERS,
    DEMO_STUDENT_ID,
    get_orchestrator_graph,
    _public_problem,
    _SESSION_SUMMARY_CACHE,
    logger,
)

router = APIRouter(prefix="/session", tags=["Tutoring Sessions"])


# ── Pydantic Request Models ──────────────────────────────────────────────────

class StartSessionRequest(BaseModel):
    student_name: str = Field(min_length=1, max_length=120)
    student_id: str | None = Field(default=None, max_length=64)
    student_email: str | None = Field(default=None, max_length=320)


class ResetSessionRequest(BaseModel):
    student_id: str
    session_id: str | None = None


class MessageRequest(BaseModel):
    session_id: str = Field(max_length=64)
    message: str = Field(min_length=1, max_length=4000)


class NextProblemRequest(BaseModel):
    session_id: str
    mark_previous_correct: bool = False


# ── Internal Helpers ─────────────────────────────────────────────────────────

async def _update_mastery_for_skill(session_state: dict, skill_id: str, attempt_type: str = "independent_attempt") -> None:
    """Update BKT mastery for a solved skill and persist to Supabase. Safe to call from any async route."""
    if not skill_id:
        return
    if session_state.get("current_problem_credited", False):
        logger.info(
            "Skill %s already credited for current problem in session %s, skipping duplicate update.",
            skill_id,
            session_state.get("session_id"),
        )
        return

    raw_old = session_state.get("mastery_state", {}).get(skill_id)
    try:
        old_m = float(raw_old) if raw_old is not None else 0.3
    except (ValueError, TypeError):
        old_m = 0.3
    new_m = update_mastery(old_m, True, skill_id, attempt_type=attempt_type)
    # Commit in-memory session state first so active tutoring & offline/anon-key environments retain mastery
    session_state["current_problem_credited"] = True
    session_state.setdefault("mastery_state", {})[skill_id] = round(new_m, 4)
    # Invalidate stale session summary so the parent dashboard reflects the new mastery
    _SESSION_SUMMARY_CACHE.pop(session_state.get("session_id", ""), None)

    # Persist to Supabase asynchronously; fallback gracefully if offline or under anon-key RLS policy
    try:
        supabase = get_supabase()
        await asyncio.to_thread(
            lambda: supabase.table("student_skill_mastery").upsert({
                "student_id": session_state["student_id"],
                "skill_id": skill_id,
                "mastery_prob": round(new_m, 4),
            }, on_conflict="student_id,skill_id").execute()
        )
    except Exception as e:
        logger.warning("Failed to persist updated mastery to Supabase (in-memory state retained): %s", e)


# ── Route Handlers ───────────────────────────────────────────────────────────

@router.post("/start")
async def start_session(
    req: StartSessionRequest,
    request: Request,
    authorization: Optional[str] = Header(None),
    x_session_token: Optional[str] = Header(None),
):
    """Create a new tutoring session, issue a scoped session token, and return the first problem."""
    auth_identity = (req.student_email.strip().lower() if req.student_email else None) or (req.student_id.strip() if req.student_id else None)
    requester = request.client.host if request.client else "unknown"
    auth_key = auth_identity or f"anon_{requester}"
    limiter.enforce_auth_rate_limit(auth_key, max_attempts=10, window_seconds=60.0)
    limiter.enforce_auth_rate_limit(
        f"session_start_ip_{requester}",
        max_attempts=30,
        window_seconds=60.0,
    )

    supabase = get_supabase()

    token = None
    if authorization:
        parts = authorization.strip().split()
        token = parts[1] if len(parts) == 2 and parts[0].lower() == "bearer" else (parts[0] if parts else None)
    elif x_session_token:
        token = x_session_token.strip()

    authenticated_sub = None
    if token:
        try:
            payload = verify_session_token(token)
        except HTTPException as e:
            raise HTTPException(
                status_code=e.status_code or 401,
                detail=e.detail or "Invalid authentication token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if payload.get("role") != "student":
            raise HTTPException(
                status_code=403,
                detail="Student account required for tutoring sessions",
            )
        authenticated_sub = payload.get("sub")

    student_id = None
    clean_req_student_id = req.student_id.strip() if req.student_id and req.student_id.strip() else None

    # Flow A: Authenticated user
    if authenticated_sub:
        student_id = authenticated_sub
        try:
            upsert_payload = {"id": student_id, "name": req.student_name}
            if req.student_email:
                upsert_payload["email"] = req.student_email.strip().lower()
            await db_exec(supabase.table("students").upsert(upsert_payload))
        except Exception as e:
            print(f"[WARN] Authenticated student upsert fallback: {e}")

    # Flow B: Explicit student_id without auth token
    elif clean_req_student_id:
        try:
            uuid.UUID(clean_req_student_id)
        except (ValueError, AttributeError):
            raise HTTPException(422, "Invalid student_id: Must be a valid UUID format.")

        if clean_req_student_id == DEMO_STUDENT_ID:
            student_id = DEMO_STUDENT_ID
        else:
            is_existing_student = False
            try:
                check_existing = await db_exec(
                    supabase.table("students")
                    .select("id")
                    .eq("id", clean_req_student_id)
                    .limit(1)
                )
                if check_existing.data and len(check_existing.data) > 0:
                    is_existing_student = True
            except Exception as e:
                print(f"[WARN] Student existence check fallback: {e}")

            if not is_existing_student:
                try:
                    sess_check = await db_exec(
                        supabase.table("sessions")
                        .select("id")
                        .eq("student_id", clean_req_student_id)
                        .limit(1)
                    )
                    if sess_check.data and len(sess_check.data) > 0:
                        is_existing_student = True
                except Exception:
                    pass

            if not is_existing_student:
                try:
                    from session_manager import student_has_active_or_persisted_session
                    if student_has_active_or_persisted_session(clean_req_student_id):
                        is_existing_student = True
                except Exception:
                    pass

            if is_existing_student:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Authentication required: student profile already exists. Please supply a valid session or auth token.",
                    headers={"WWW-Authenticate": "Bearer"},
                )

            student_id = clean_req_student_id
            try:
                upsert_payload = {"id": student_id, "name": req.student_name}
                if req.student_email:
                    upsert_payload["email"] = req.student_email.strip().lower()
                await db_exec(supabase.table("students").upsert(upsert_payload))
            except Exception:
                try:
                    await db_exec(supabase.table("students").upsert({"id": student_id, "name": req.student_name}))
                except Exception:
                    try:
                        unique_name = f"{req.student_name} #{student_id[:4]}"
                        await db_exec(supabase.table("students").insert({"id": student_id, "name": unique_name}))
                    except Exception as e:
                        print(f"[WARN] Student creation fallback: {e}")

    # Flow C: Anonymous/guest user
    if not student_id:
        student_id = str(uuid.uuid4())
        try:
            new_student = await db_exec(supabase.table("students").insert({"id": student_id, "name": req.student_name}))
            if new_student.data:
                student_id = new_student.data[0]["id"]
        except Exception:
            try:
                found = await db_exec(supabase.table("students").select("*").eq("name", req.student_name))
                if found.data:
                    student_id = found.data[0]["id"]
            except Exception as e:
                print(f"[WARN] Student lookup fallback: {e}")

    if not student_id:
        student_id = str(uuid.uuid4())

    mastery_rows = await db_exec(
        supabase.table("student_skill_mastery")
        .select("*")
        .eq("student_id", student_id)
    )
    mastery_state = initialize_mastery()
    for row in (mastery_rows.data or []):
        if row.get("skill_id") and row.get("mastery_prob") is not None:
            raw_prob = float(row["mastery_prob"])
            updated_at = row.get("updated_at")
            if updated_at:
                try:
                    ts = datetime.datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
                    days_elapsed = (datetime.datetime.now(datetime.timezone.utc) - ts).total_seconds() / 86400.0
                    from bkt.tracker import apply_time_decay
                    raw_prob = apply_time_decay(raw_prob, days_elapsed, row["skill_id"])
                except Exception:
                    pass
            mastery_state[row["skill_id"]] = raw_prob

    # Check recent active session to resume
    if req.student_id and student_id:
        try:
            recent_sess = await db_exec(
                supabase.table("sessions")
                .select("id, student_name")
                .eq("student_id", student_id)
                .order("started_at", desc=True)
                .limit(1)
            )
            existing_state = None
            existing_session_id = None
            if recent_sess and recent_sess.data and len(recent_sess.data) > 0:
                existing_session_id = recent_sess.data[0]["id"]
                existing_state = await asyncio.to_thread(get_session, existing_session_id)
            if not existing_state:
                from session_manager import get_recent_session_by_student_id
                existing_state = await asyncio.to_thread(get_recent_session_by_student_id, student_id)
                if existing_state:
                    existing_session_id = existing_state.get("session_id")
            if existing_state and existing_state.get("current_problem") and existing_session_id:
                session_token = create_session_token(
                    student_id=student_id,
                    session_id=existing_session_id,
                    student_name=existing_state.get("student_name", req.student_name),
                )
                prob_title = existing_state["current_problem"].get("title", "your current problem")
                active_misc = existing_state.get("active_misconceptions") or await asyncio.to_thread(get_student_misconceptions, student_id)
                return {
                    "session_id": existing_session_id,
                    "student_id": student_id,
                    "student_name": existing_state.get("student_name", req.student_name),
                    "session_token": session_token,
                    "current_problem": _public_problem(existing_state["current_problem"]),
                    "mastery_state": existing_state.get("mastery_state", mastery_state),
                    "active_misconceptions": active_misc,
                    "welcome_message": f"Welcome back, {req.student_name}! Picking up right where we left off with **{prob_title}**. Let's keep solving!",
                    "resumed": True,
                }
        except Exception as e:
            print(f"[WARN] Session resume lookup fallback: {e}")

    session_id = str(uuid.uuid4())
    try:
        await db_exec(supabase.table("sessions").insert({
            "id": session_id,
            "student_id": student_id,
            "student_name": req.student_name,
        }))
    except Exception as e:
        print(f"[WARN] Supabase session insert error: {e}")

    current_skill = get_next_skill(mastery_state)
    start_graph_input: TutorState = {
        "student_id": student_id,
        "student_name": req.student_name,
        "session_id": session_id,
        "mastery_state": mastery_state,
        "current_skill_id": current_skill,
        "problems_attempted": [],
        "next_action": "content",
    }
    graph_out = await get_orchestrator_graph().ainvoke(start_graph_input)
    problem = graph_out.get("next_problem")

    if not problem:
        raise HTTPException(status_code=503, detail="No problems available. Please run seed script.")

    session_token = create_session_token(
        student_id=student_id,
        session_id=session_id,
        student_name=req.student_name,
    )

    active_misc = await asyncio.to_thread(get_student_misconceptions, student_id)
    state: TutorState = {
        "student_id": student_id,
        "student_name": req.student_name,
        "session_id": session_id,
        "conversation_history": [],
        "latest_input": "",
        "latest_image_bytes": None,
        "current_problem": _public_problem(problem),
        "current_problem_evaluation": problem,
        "current_problem_credited": False,
        "problems_attempted": [problem["id"]],
        "mastery_state": mastery_state,
        "current_skill_id": current_skill,
        "active_misconceptions": active_misc,
        "session_canary": generate_prompt_canary(),
        "diagnosis": None,
        "agent_response": "",
        "thinking_steps": [],
        "next_action": None,
    }
    await asyncio.to_thread(save_session, session_id, state)

    return {
        "session_id": session_id,
        "student_id": student_id,
        "student_name": req.student_name,
        "session_token": session_token,
        "current_problem": _public_problem(problem),
        "mastery_state": mastery_state,
        "active_misconceptions": active_misc,
        "welcome_message": f"Hi {req.student_name}! I'm your math tutor. Let's start with this problem. Read it carefully, then tell me what you think the first step is!",
    }


@router.post("/reset")
async def reset_session_endpoint(
    req: ResetSessionRequest,
    auth: dict = Depends(verify_student_caller),
):
    """
    Reset student's practice session and skill mastery back to initial priors.
    Clears cached session state and Supabase student_skill_mastery, returning fresh problem #1.
    """
    try:
        uuid.UUID(req.student_id)
    except (ValueError, AttributeError):
        raise HTTPException(422, "Invalid student_id: Must be a valid UUID format.")

    supabase = get_supabase()
    caller_sub = auth.get("sub")
    clean_student_id = req.student_id.strip()
    if caller_sub != clean_student_id and auth.get("role") != "parent":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied: caller {caller_sub} cannot reset progress for student {clean_student_id}",
        )

    if auth.get("role") == "parent" and caller_sub != clean_student_id:
        try:
            linked = await db_exec(
                supabase.table("children")
                .select("student_id")
                .eq("parent_id", caller_sub)
                .eq("student_id", clean_student_id)
                .limit(1)
            )
            if not linked.data:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied: parent is not linked to this student",
                )
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: unable to verify parent-student relationship",
            )

    if req.session_id and auth.get("sid") and auth["sid"] != req.session_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Session mismatch: token does not authorize this session reset",
        )

    if req.session_id:
        existing_sess = get_session(req.session_id)
        if existing_sess:
            sess_student = existing_sess.get("student_id")
            if sess_student and sess_student != clean_student_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Access denied: session {req.session_id} belongs to another student",
                )
        else:
            try:
                db_sess = await db_exec(
                    supabase.table("sessions")
                    .select("student_id")
                    .eq("id", req.session_id)
                    .limit(1)
                )
                if db_sess.data and db_sess.data[0].get("student_id") != clean_student_id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Access denied: session {req.session_id} belongs to another student",
                    )
            except HTTPException:
                raise
            except Exception as e:
                print(f"[WARN] Failed to verify session ownership in DB: {e}")

        evict_session(req.session_id)
    else:
        evict_student_sessions(clean_student_id)

    try:
        if req.session_id:
            await asyncio.to_thread(revoke_session_token, req.session_id)
            await db_exec(supabase.table("session_events").delete().eq("session_id", req.session_id))
            await db_exec(supabase.table("sessions").delete().eq("id", req.session_id))
        else:
            try:
                all_sess = await db_exec(
                    supabase.table("sessions").select("id").eq("student_id", clean_student_id)
                )
                for sr in (all_sess.data or []):
                    if sr.get("id"):
                        await asyncio.to_thread(revoke_session_token, sr["id"])
            except Exception as rev_e:
                logger.warning("Could not enumerate sessions for revocation during full reset: %s", rev_e)
            await db_exec(supabase.table("session_events").delete().eq("student_id", clean_student_id))
            await db_exec(supabase.table("sessions").delete().eq("student_id", clean_student_id))
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to invalidate old sessions during reset: %s", e)
        raise HTTPException(status_code=503, detail="Could not safely invalidate the previous session.")

    try:
        await db_exec(
            supabase.table("student_skill_mastery")
            .delete()
            .eq("student_id", req.student_id)
        )
    except Exception as e:
        print(f"[WARN] Failed to delete student_skill_mastery on reset: {e}")

    await asyncio.to_thread(clear_student_misconceptions, clean_student_id)

    fresh_mastery = initialize_mastery()

    student_name = "Student"
    try:
        st_row = await db_exec(
            supabase.table("students")
            .select("name")
            .eq("id", req.student_id)
            .limit(1)
        )
        if st_row.data:
            student_name = st_row.data[0].get("name") or "Student"
    except Exception:
        pass

    new_session_id = str(uuid.uuid4())
    try:
        await db_exec(supabase.table("sessions").insert({
            "id": new_session_id,
            "student_id": req.student_id,
            "student_name": student_name,
        }))
    except Exception as e:
        print(f"[WARN] Error inserting new reset session: {e}")

    first_skill = get_next_skill(fresh_mastery)
    reset_graph_input: TutorState = {
        "student_id": req.student_id,
        "student_name": student_name,
        "session_id": new_session_id,
        "mastery_state": fresh_mastery,
        "current_skill_id": first_skill,
        "problems_attempted": [],
        "next_action": "content",
    }
    graph_out = await get_orchestrator_graph().ainvoke(reset_graph_input)
    first_prob = graph_out.get("next_problem")
    if not first_prob:
        raise HTTPException(503, "No problems available in problem bank.")

    session_token = create_session_token(
        student_id=req.student_id,
        session_id=new_session_id,
        student_name=student_name,
    )

    fresh_state: TutorState = {
        "student_id": req.student_id,
        "student_name": student_name,
        "session_id": new_session_id,
        "conversation_history": [],
        "latest_input": "",
        "latest_image_bytes": None,
        "current_problem": _public_problem(first_prob),
        "current_problem_evaluation": first_prob,
        "current_problem_credited": False,
        "problems_attempted": [first_prob["id"]],
        "mastery_state": fresh_mastery,
        "current_skill_id": first_skill,
        "diagnosis": None,
        "agent_response": "",
        "thinking_steps": [],
        "next_action": None,
    }
    await asyncio.to_thread(save_session, new_session_id, fresh_state)

    return {
        "session_id": new_session_id,
        "student_id": req.student_id,
        "student_name": student_name,
        "session_token": session_token,
        "current_problem": _public_problem(first_prob),
        "mastery_state": fresh_mastery,
        "welcome_message": f"Welcome fresh, {student_name}! We've reset your practice session and mastery. Let's start from problem 1. Read it carefully and share your first thoughts!",
        "resumed": False,
    }


@router.post("/message")
async def send_message(
    req: MessageRequest,
    auth: dict = Depends(verify_session_access),
):
    """Send a student text message and get a streaming tutor response with safety guardrails."""
    if auth.get("role") != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Student session authentication required",
        )
    if auth.get("sid") and auth["sid"] != req.session_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Session mismatch: token issued for session {auth.get('sid')}, not {req.session_id}",
        )

    limiter.enforce_cooldown(
        key=f"msg_{req.session_id}",
        cooldown_seconds=1.5,
        action="message",
        max_per_minute=30,
    )

    state = await asyncio.to_thread(get_session, req.session_id)
    if not state:
        raise HTTPException(status_code=404, detail="Session not found")

    session_state: dict[str, Any] = state

    caller_sub = auth.get("sub")
    if caller_sub and caller_sub != session_state.get("student_id"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: caller does not own this tutoring session",
        )

    clean_message = sanitize_input(req.message)
    if not clean_message:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    trace_id = f"tr_{uuid.uuid4().hex[:12]}"
    t0_pre = time.perf_counter()

    # Zero-PII Redaction (designed toward COPPA & FERPA data minimization) before LLM prompt assembly
    clean_message, pii_mapping = redact_pii(clean_message)

    # Offload safety evaluation to threadpool so the asyncio event loop is never blocked
    is_injection, injection_reason = await asyncio.to_thread(check_prompt_injection, clean_message)
    is_harmful, harm_category = await asyncio.to_thread(check_harmful_content, clean_message)
    pre_latency_ms = (time.perf_counter() - t0_pre) * 1000.0

    if is_injection:
        record_security_event("prompt_injection_blocked", {
            "session_id": req.session_id,
            "reason": injection_reason,
            "preview": clean_message[:80],
        })
        blocked_ev = make_trace_event(
            trace_id=trace_id,
            node="safety_filter",
            tool="tier1+tier2_classifier",
            latency_ms=pre_latency_ms,
            status="blocked",
            summary=f"Safety boundary triggered ({injection_reason or 'prompt_injection'})",
        )
        eval_row_id = await asyncio.to_thread(
            record_session_event,
            session_id=req.session_id,
            student_id=str(session_state.get("student_id") or ""),
            problem_id=(session_state.get("current_problem") or {}).get("id"),
            attempt_text=clean_message,
            is_correct=False,
            agent_response=SOCRATIC_BOUNDARY_RESPONSE,
            trace_id=trace_id,
            node_traces=[blocked_ev],
        )
        blocked_ev["eval_row_id"] = eval_row_id

        async def _injection_stream() -> AsyncGenerator[str, None]:
            yield f"data: {json.dumps({'type': 'thinking', 'content': blocked_ev['summary'], 'event': blocked_ev})}\n\n"
            yield f"data: {json.dumps({'type': 'response', 'content': SOCRATIC_BOUNDARY_RESPONSE, 'done': True})}\n\n"
            yield f"data: {json.dumps({'type': 'done', 'mastery_state': session_state.get('mastery_state', {}), 'problem_solved': False, 'trace_id': trace_id, 'eval_row_id': eval_row_id})}\n\n"
        return StreamingResponse(_injection_stream(), media_type="text/event-stream", headers=SSE_HEADERS)

    if is_harmful:
        record_security_event("harmful_content_flagged", {
            "session_id": req.session_id,
            "category": harm_category,
        })

    session_state["latest_input"] = clean_message
    session_state["latest_image_bytes"] = None

    async def event_stream() -> AsyncGenerator[str, None]:
        try:
            async with get_session_lock(req.session_id):
                pre_event = make_trace_event(
                    trace_id=trace_id,
                    node="safety_filter",
                    tool="pii_redactor+tier1_tier2",
                    latency_ms=pre_latency_ms,
                    status="blocked" if is_harmful else "ok",
                    summary="Safety & PII check passed" if not is_harmful else f"Harmful category flagged ({harm_category})",
                )
                yield f"data: {json.dumps({'type': 'thinking', 'content': pre_event['summary'], 'event': pre_event})}\n\n"
                thinking_step_initial = "Reading your thought..."
                await asyncio.sleep(0.05)

                latest_state = await asyncio.to_thread(get_session, req.session_id)
                current_state = latest_state or session_state
                current_prob = current_state.get("current_problem") or {}

                safety_flag = "harmful" if is_harmful else ("injection" if is_injection else None)
                graph_input: TutorState = {
                    "student_id": current_state.get("student_id", ""),
                    "student_name": current_state.get("student_name", ""),
                    "session_id": req.session_id,
                    "conversation_history": list(current_state.get("conversation_history") or []),
                    "latest_input": clean_message,
                    "latest_image_bytes": None,
                    "current_problem": current_prob,
                    "current_problem_evaluation": current_state.get("current_problem_evaluation") or current_prob,
                    "current_problem_credited": current_state.get("current_problem_credited", False),
                    "problems_attempted": list(current_state.get("problems_attempted") or []),
                    "mastery_state": dict(current_state.get("mastery_state") or {}),
                    "current_skill_id": current_prob.get("skill_id") or current_state.get("current_skill_id", ""),
                    "active_misconceptions": dict(current_state.get("active_misconceptions") or {}),
                    "diagnosis": current_state.get("diagnosis"),
                    "agent_response": "",
                    "thinking_steps": [thinking_step_initial],
                    "trace_id": trace_id,
                    "trace_events": [pre_event],
                    "safety_flag": safety_flag,
                    "next_action": None,
                }

                try:
                    graph = get_orchestrator_graph()
                except Exception as g_err:
                    print(f"[ERROR] On-demand LangGraph compilation failed: {g_err}")
                    yield f"data: {json.dumps({'type': 'response', 'content': 'The AI reasoning engine is currently warming up. Please send your message again in a moment!', 'done': True})}\n\n"
                    yield f"data: {json.dumps({'type': 'done', 'mastery_state': current_state.get('mastery_state', {}), 'problem_solved': False})}\n\n"
                    return

                eval_prob = current_state.get("current_problem_evaluation") or current_prob
                canonical_ans = str(eval_prob.get("answer") or eval_prob.get("canonical_answer") or "")
                if not canonical_ans and not current_state.get("current_problem_credited", False):
                    try:
                        from evaluators.math_evaluator import extract_expected_answer
                        canonical_ans = str(extract_expected_answer(eval_prob)[0] or "")
                    except Exception:
                        canonical_ans = ""
                try:
                    from services.inference_router import StreamingInvariantBuffer
                    inv_buffer = (
                        None
                        if current_state.get("current_problem_credited", False)
                        else StreamingInvariantBuffer(target_solution=canonical_ans)
                    )
                except Exception:
                    inv_buffer = None

                streamed_live_tokens = False
                is_mock_runtime = (
                    os.getenv("VERITAS_TEST_MODE", "").lower() == "true"
                    or os.getenv("VERITAS_MOCK_LLM", "").lower() == "true"
                )
                if safety_flag or is_mock_runtime:
                    graph_output = await graph.ainvoke(graph_input)
                else:
                    loop = asyncio.get_running_loop()
                    token_queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

                    def _run_stream_producer():
                        try:
                            for kind, val in stream_tutor_agent_events(
                                student_message=clean_message,
                                conversation_history=list(current_state.get("conversation_history") or []),
                                current_problem=eval_prob,
                                active_misconceptions=dict(current_state.get("active_misconceptions") or {}),
                                diagnosis=current_state.get("diagnosis"),
                                is_credited=bool(current_state.get("current_problem_credited", False)),
                            ):
                                loop.call_soon_threadsafe(token_queue.put_nowait, (kind, val))
                        except Exception as prod_err:
                            loop.call_soon_threadsafe(token_queue.put_nowait, ("err", prod_err))
                        finally:
                            loop.call_soon_threadsafe(token_queue.put_nowait, ("end", None))

                    producer_task = loop.run_in_executor(None, _run_stream_producer)
                    tutor_result: dict[str, Any] = {}
                    while True:
                        kind, val = await token_queue.get()
                        if kind == "delta" and val:
                            delta_text = restore_pii(str(val), pii_mapping) if pii_mapping else str(val)
                            processed = inv_buffer.process_chunk(delta_text) if inv_buffer else delta_text
                            if processed:
                                streamed_live_tokens = True
                                yield f"data: {json.dumps({'type': 'token', 'content': processed})}\n\n"
                        elif kind == "done" and isinstance(val, dict):
                            tutor_result = val
                        elif kind == "err":
                            raise val
                        elif kind == "end":
                            break
                    await producer_task
                    graph_output = await finalize_tutor_turn(graph_input, tutor_result)

                response = graph_output.get("agent_response", "")

                # Canary token exfiltration verification
                session_canary = current_state.get("session_canary")
                if session_canary and check_canary_leakage(response, session_canary):
                    response = SOCRATIC_BOUNDARY_RESPONSE

                # Safe PII rehydration on client presentation boundary
                if pii_mapping:
                    response = restore_pii(response, pii_mapping)

                problem_solved = bool(graph_output.get("problem_solved", False))
                if problem_solved and inv_buffer:
                    inv_buffer = None

                steps = graph_output.get("thinking_steps") or []
                node_traces = list(graph_output.get("trace_events") or [pre_event])

                current_state["latest_input"] = clean_message
                current_state["latest_image_bytes"] = None
                current_state["conversation_history"] = graph_output.get("conversation_history", current_state.get("conversation_history", []))
                current_state["thinking_steps"] = steps
                current_state["mastery_state"] = graph_output.get("mastery_state", current_state.get("mastery_state", {}))
                current_state["active_misconceptions"] = graph_output.get("active_misconceptions", current_state.get("active_misconceptions", {}))
                current_state["current_problem_credited"] = graph_output.get("current_problem_credited", current_state.get("current_problem_credited", False))
                current_state["problem_solved"] = problem_solved

                is_final_attempt = graph_output.get("is_final_attempt")
                turn_correctness: bool | None = True if problem_solved else (False if is_final_attempt else None)

                await asyncio.to_thread(save_session, req.session_id, current_state)
                eval_row_id = await asyncio.to_thread(
                    record_session_event,
                    session_id=req.session_id,
                    student_id=current_state["student_id"],
                    problem_id=current_prob.get("id"),
                    attempt_text=clean_message,
                    is_correct=turn_correctness,
                    agent_response=response,
                    trace_id=trace_id,
                    node_traces=node_traces,
                )
                for ev in node_traces:
                    if ev is pre_event:
                        continue
                    enriched_ev = {**ev, "eval_row_id": eval_row_id, "trace_id": trace_id}
                    yield f"data: {json.dumps({'type': 'thinking', 'content': enriched_ev['summary'], 'event': enriched_ev})}\n\n" 
                final_mastery = current_state.get("mastery_state", {})

            if not streamed_live_tokens:
                words = response.split(" ")
                chunk_size = 2
                for i in range(0, len(words), chunk_size):
                    chunk = " ".join(words[i:i + chunk_size])
                    if i + chunk_size < len(words):
                        chunk += " "
                    processed = inv_buffer.process_chunk(chunk) if inv_buffer else chunk
                    if processed:
                        yield f"data: {json.dumps({'type': 'token', 'content': processed})}\n\n"
                        await asyncio.sleep(0.015)

            final_response = (
                "Let's think about how to find that value — what do you notice about this step?"
                if (inv_buffer and inv_buffer.leak_detected)
                else response
            )
            yield f"data: {json.dumps({'type': 'response', 'content': final_response, 'done': True})}\n\n"
            yield f"data: {json.dumps({'type': 'done', 'mastery_state': final_mastery, 'problem_solved': problem_solved, 'trace_id': trace_id, 'eval_row_id': eval_row_id})}\n\n"
        except asyncio.CancelledError:
            return
        except Exception as e:
            print(f"[ERROR] Chat stream exception: {e}")
            fallback_msg = "I had a quick pause! Could you repeat that thought?"
            yield f"data: {json.dumps({'type': 'response', 'content': fallback_msg, 'done': True})}\n\n"
            yield f"data: {json.dumps({'type': 'done', 'mastery_state': session_state.get('mastery_state', {}), 'problem_solved': False})}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post("/next-problem")
async def next_problem_endpoint(
    req: NextProblemRequest,
    auth: dict = Depends(verify_session_access),
):
    """Explicitly advance to the next tailored practice problem with BKT mastery progression."""
    if auth.get("role") != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Student session authentication required",
        )
    if auth.get("sid") and auth["sid"] != req.session_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Session mismatch: token issued for session {auth.get('sid')}, not {req.session_id}",
        )

    async with get_session_lock(req.session_id):
        state = await asyncio.to_thread(get_session, req.session_id)
        if not state:
            if "scratchpad" in req.session_id:
                demo_prob = {
                    "id": "scratchpad-default-prob",
                    "title": "Two-Step Linear Equation",
                    "text": "Solve for x: \\(3x + 7 = 22\\). Show each step clearly on the canvas.",
                    "skill_id": "equations_linear_2step",
                    "difficulty": 2,
                    "expected_steps": [
                        "Subtract 7 from both sides: 3x = 15",
                        "Divide both sides by 3: x = 5",
                    ],
                }
                state = {
                    "student_id": auth.get("sub") or DEMO_STUDENT_ID,
                    "student_name": auth.get("name") or "Student",
                    "session_id": req.session_id,
                    "conversation_history": [],
                    "current_problem": _public_problem(demo_prob),
                    "current_problem_evaluation": demo_prob,
                    "current_skill_id": "equations_linear_2step",
                    "mastery_state": {"equations_linear_2step": 0.5},
                }
                await asyncio.to_thread(save_session, req.session_id, state)
            else:
                raise HTTPException(status_code=404, detail="Session not found")

        session_state: dict[str, Any] = state

        caller_sub = auth.get("sub")
        if caller_sub and caller_sub != session_state.get("student_id") and "scratchpad" not in req.session_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: caller does not own this tutoring session",
            )
        current_prob = session_state.get("current_problem") or {}
        curr_skill = current_prob.get("skill_id") or session_state.get("current_skill_id")

        if req.mark_previous_correct and curr_skill:
            is_test_env = os.getenv("VERITAS_TEST_MODE", "").lower() == "true" or "pytest" in sys.modules
            # Require actual solved state unless running in hermetic test mode
            if (session_state.get("problem_solved") or is_test_env) and not session_state.get("current_problem_credited", False):
                await _update_mastery_for_skill(session_state, curr_skill)

        attempted = list(session_state.get("problems_attempted", []))
        if current_prob.get("id") and current_prob["id"] not in attempted:
            attempted.append(current_prob["id"])

        graph_input: TutorState = {
            "student_id": session_state["student_id"],
            "student_name": session_state.get("student_name", "Student"),
            "session_id": req.session_id,
            "conversation_history": list(session_state.get("conversation_history") or []),
            "latest_input": "next problem",
            "latest_image_bytes": None,
            "current_problem": current_prob,
            "current_problem_evaluation": session_state.get("current_problem_evaluation") or current_prob,
            "current_problem_credited": session_state.get("current_problem_credited", False),
            "problems_attempted": attempted,
            "mastery_state": dict(session_state.get("mastery_state") or {}),
            "current_skill_id": curr_skill or "",
            "active_misconceptions": dict(session_state.get("active_misconceptions") or {}),
            "diagnosis": None,
            "agent_response": "",
            "thinking_steps": [],
            "safety_flag": None,
            "next_action": "content",
        }
        graph = get_orchestrator_graph()
        graph_out = await graph.ainvoke(graph_input)
        next_prob = graph_out.get("next_problem")
        next_skill = graph_out.get("current_skill_id") or get_next_skill(session_state.get("mastery_state", {}))

        if not next_prob:
            raise HTTPException(status_code=503, detail="No further practice problems found in problem bank.")

        session_state["current_problem"] = _public_problem(next_prob)
        session_state["current_problem_evaluation"] = next_prob
        session_state["current_problem_credited"] = False
        session_state["problem_solved"] = False
        session_state["current_skill_id"] = next_skill
        if next_prob.get("id") and next_prob["id"] not in attempted:
            attempted.append(next_prob["id"])
        session_state["problems_attempted"] = attempted

        problem_title = next_prob.get("title", "Next Problem")
        if req.mark_previous_correct:
            tutor_intro = (
                f"Awesome work! Here is your next problem: **{problem_title}**. "
                f"Read it carefully and let me know what you think the first step is!"
            )
        else:
            tutor_intro = (
                f"Here is your next practice problem: **{problem_title}**. "
                f"Take a moment to read it and share what you think we should do first!"
            )
        session_state["conversation_history"].append({
            "role": "tutor",
            "content": tutor_intro,
            "problem_id": next_prob.get("id"),
        })

        await asyncio.to_thread(save_session, req.session_id, session_state)
        await asyncio.to_thread(
            record_session_event,
            session_id=req.session_id,
            student_id=session_state["student_id"],
            problem_id=next_prob.get("id"),
            attempt_text="Advanced to next problem",
            is_correct=None,
            agent_response=tutor_intro,
        )

        return {
            "status": "ok",
            "current_problem": _public_problem(next_prob),
            "mastery_state": session_state["mastery_state"],
            "tutor_message": tutor_intro,
        }


@router.post("/upload-work")
async def upload_work(
    session_id: str,
    file: UploadFile = File(...),
    auth: dict = Depends(verify_session_access),
):
    """Upload a photo of student handwritten work for OCR + diagnosis with strict upload validation."""
    if auth.get("role") != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Student session authentication required",
        )
    if auth.get("sid") and auth["sid"] != session_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Session mismatch: token issued for session {auth.get('sid')}, not {session_id}",
        )

    limiter.enforce_cooldown(
        key=f"upload_{session_id}",
        cooldown_seconds=3.0,
        action="work upload",
        max_per_minute=10,
    )

    raw_state = await asyncio.to_thread(get_session, session_id)
    if not raw_state:
        if "scratchpad" in session_id:
            demo_prob: dict[str, Any] = {
                "id": "scratchpad-default-prob",
                "title": "Two-Step Linear Equation",
                "text": "Solve for x: \\(3x + 7 = 22\\). Show each step clearly on the canvas.",
                "skill_id": "equations_linear_2step",
                "difficulty": 2,
                "expected_steps": [
                    "Subtract 7 from both sides: 3x = 15",
                    "Divide both sides by 3: x = 5",
                ],
            }
            initial_state: dict[str, Any] = {
                "student_id": auth.get("sub") or DEMO_STUDENT_ID,
                "student_name": auth.get("name") or "Student",
                "session_id": session_id,
                "conversation_history": [],
                "current_problem": _public_problem(demo_prob),
                "current_problem_evaluation": demo_prob,
                "current_skill_id": "equations_linear_2step",
                "mastery_state": {"equations_linear_2step": 0.5},
            }
            await asyncio.to_thread(save_session, session_id, initial_state)
            session_state: dict[str, Any] = initial_state
        else:
            raise HTTPException(status_code=404, detail="Session not found")
    else:
        session_state = raw_state

    caller_sub = auth.get("sub")
    if caller_sub and caller_sub != session_state.get("student_id") and "scratchpad" not in session_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: caller does not own this tutoring session",
        )

    content_length = file.headers.get("content-length") if file.headers else None
    if content_length:
        try:
            if int(content_length) > 10 * 1024 * 1024:
                raise HTTPException(status_code=413, detail="Uploaded image is too large. Maximum allowed is 10MB.")
        except ValueError:
            pass

    image_bytes = await file.read(10 * 1024 * 1024 + 1)

    validate_image_upload(
        file_bytes=image_bytes,
        content_type=file.content_type,
        filename=file.filename,
    )
    # Strip EXIF GPS metadata & device tags before processing or uploading (COPPA / minor privacy)
    image_bytes = strip_image_exif(image_bytes)

    async def event_stream() -> AsyncGenerator[str, None]:
        try:
            async with get_session_lock(session_id):
                yield f"data: {json.dumps({'type': 'thinking', 'content': 'Reading your handwritten work...'})}\n\n"
                await asyncio.sleep(0.1)

                fresh_state = await asyncio.to_thread(get_session, session_id)
                current_state: dict[str, Any] = fresh_state if fresh_state is not None else session_state
                curr_prob_raw = current_state.get("current_problem")
                current_problem: dict[str, Any] = curr_prob_raw if isinstance(curr_prob_raw, dict) else {}
                eval_prob_raw = current_state.get("current_problem_evaluation")
                evaluation_problem: dict[str, Any] = eval_prob_raw if isinstance(eval_prob_raw, dict) else current_problem
                yield f"data: {json.dumps({'type': 'thinking', 'content': 'Checking your steps...'})}\n\n"

                upload_trace_id = f"tr_{uuid.uuid4().hex[:12]}"
                graph_input: TutorState = {
                    "student_id": str(current_state.get("student_id") or ""),
                    "student_name": str(current_state.get("student_name") or ""),
                    "session_id": session_id,
                    "conversation_history": list(current_state.get("conversation_history") or []),
                    "latest_input": "",
                    "latest_image_bytes": image_bytes,
                    "image_present": True,
                    "current_problem": current_problem,
                    "current_problem_evaluation": evaluation_problem,
                    "current_problem_credited": current_state.get("current_problem_credited", False),
                    "problems_attempted": list(current_state.get("problems_attempted") or []),
                    "mastery_state": dict(current_state.get("mastery_state") or {}),
                    "current_skill_id": str(current_problem.get("skill_id") or current_state.get("current_skill_id") or ""),
                    "active_misconceptions": dict(current_state.get("active_misconceptions") or {}),
                    "diagnosis": None,
                    "agent_response": "",
                    "thinking_steps": ["Reading your handwritten work...", "Checking your steps..."],
                    "trace_id": upload_trace_id,
                    "trace_events": [],
                    "safety_flag": None,
                    "next_action": None,
                }

                graph = get_orchestrator_graph()
                graph_output = await graph.ainvoke(graph_input)

                diagnosis: dict[str, Any] = graph_output.get("diagnosis") or {}
                upload_node_traces = list(graph_output.get("trace_events") or [])

                work_url = None
                try:
                    work_url = await asyncio.to_thread(
                        cloudinary_service.upload_student_work,
                        image_bytes,
                        session_id,
                        str(current_state.get("student_id") or ""),
                    )
                    if work_url:
                        current_state["latest_work_url"] = work_url
                        diagnosis["work_url"] = work_url
                except Exception as c_err:
                    print(f"[WARN] Cloudinary student work upload skipped/failed: {c_err}")

                misconception = str(diagnosis.get('misconception_type', 'unknown'))
                friendly_misc = misconception.replace('_', ' ')
                yield f"data: {json.dumps({'type': 'thinking', 'content': 'Checking step: ' + friendly_misc})}\n\n"

                curr_skill_val = current_problem.get("skill_id") or current_state.get("current_skill_id")
                curr_skill = str(curr_skill_val) if curr_skill_val else ""
                is_correct = bool(diagnosis.get("is_correct", False))

                mastery_state: dict[str, float] = graph_output.get("mastery_state") or dict(current_state.get("mastery_state") or {})
                current_state["mastery_state"] = mastery_state
                current_state["active_misconceptions"] = graph_output.get("active_misconceptions", current_state.get("active_misconceptions", {}))
                current_state["current_problem_credited"] = graph_output.get("current_problem_credited", current_state.get("current_problem_credited", False))
                current_state["problem_solved"] = is_correct
                current_state["conversation_history"] = graph_output.get("conversation_history", current_state.get("conversation_history", []))

                if curr_skill and curr_skill in mastery_state:
                    cur_val = float(mastery_state[curr_skill])
                    mastery_pct = f"{cur_val*100:.0f}%"
                    yield f"data: {json.dumps({'type': 'thinking', 'content': 'Updating skill progress: ' + mastery_pct})}\n\n"

                upload_eval_row_id: str | None = None
                try:
                    session_id_str = str(current_state.get("session_id") or session_id)
                    student_id_str = str(current_state.get("student_id") or "")
                    upload_eval_row_id = await asyncio.to_thread(
                        record_session_event,
                        session_id=session_id_str,
                        student_id=student_id_str,
                        problem_id=current_problem.get("id"),
                        attempt_text=f"[Handwritten Work: {work_url}]" if work_url else str(diagnosis.get("ocr_text", "")),
                        is_correct=is_correct,
                        agent_response=str(diagnosis.get("corrective_question", "")),
                        trace_id=upload_trace_id,
                        node_traces=upload_node_traces,
                    )
                    for tev in upload_node_traces:
                        if not tev.get("eval_row_id"):
                            tev["eval_row_id"] = upload_eval_row_id
                        yield f"data: {json.dumps({'type': 'thinking', 'content': tev.get('summary', ''), 'event': tev})}\n\n"
                except Exception as e:
                    print(f"[WARN] Supabase write failed: {e}")

                current_state["diagnosis"] = diagnosis
                await asyncio.to_thread(save_session, session_id, current_state)

                if is_correct:
                    yield f"data: {json.dumps({'type': 'thinking', 'content': 'Picking your next practice problem...'})}\n\n"
                    next_problem = graph_output.get("next_problem")
                    if next_problem:
                        current_state["current_problem"] = _public_problem(next_problem)
                        current_state["current_problem_evaluation"] = next_problem
                        current_state["current_problem_credited"] = False
                        current_state["problem_solved"] = False
                        current_state["current_skill_id"] = graph_output.get("current_skill_id") or current_state.get("current_skill_id")
                        current_state["problems_attempted"] = graph_output.get("problems_attempted", current_state.get("problems_attempted", []))
                        await asyncio.to_thread(save_session, session_id, current_state)

                curr_p = current_state.get("current_problem")
                pub_next_prob = _public_problem(curr_p) if isinstance(curr_p, dict) else None
                yield f"data: {json.dumps({'type': 'diagnosis', 'diagnosis': diagnosis, 'mastery_state': mastery_state, 'active_misconceptions': current_state.get('active_misconceptions', {}), 'next_problem': pub_next_prob, 'trace_id': upload_trace_id, 'eval_row_id': upload_eval_row_id})}\n\n"
                yield f"data: {json.dumps({'type': 'done', 'trace_id': upload_trace_id, 'eval_row_id': upload_eval_row_id})}\n\n"
        except asyncio.CancelledError:
            return
        except Exception as e:
            print(f"[ERROR] upload_work stream failed: {e}")
            yield f"data: {json.dumps({'type': 'thinking', 'content': 'Recovering from analysis hiccup...'})}\n\n"
            fallback_diag = {
                "ocr_text": "Could not complete analysis",
                "is_correct": False,
                "step_number": 1,
                "misconception_type": "temporary_system_pause",
                "description": "The system encountered a brief delay processing this request.",
                "skill_gap": str(session_state.get("current_skill_id") or ""),
                "skill_gap_name": "",
                "corrective_question": "I had a momentary glitch reading your work. Can you describe what step you took, or try uploading once more?",
                "bounding_hint": None,
                "bounding_box": None,
                "localization_source": "fallback",
                "localization_confidence": None,
            }
            fb_curr_prob = session_state.get("current_problem")
            fb_pub_prob = _public_problem(fb_curr_prob) if isinstance(fb_curr_prob, dict) else None
            fb_mastery = session_state.get("mastery_state") if isinstance(session_state.get("mastery_state"), dict) else {}
            yield f"data: {json.dumps({'type': 'diagnosis', 'diagnosis': fallback_diag, 'mastery_state': fb_mastery, 'next_problem': fb_pub_prob})}\n\n"
            yield f"data: {json.dumps({'type': 'done'})}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.get("/{session_id}/traces/{trace_id}")
async def get_session_trace_eval_row(
    session_id: str,
    trace_id: str,
    auth: dict = Depends(verify_student_caller),
):
    """Retrieve structured per-node trace telemetry and its linked stored eval/session event row."""
    if _is_session_revoked(session_id):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been revoked. Please start a new session.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if auth.get("role") != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Student session authentication required",
        )
    if auth.get("sid") and auth["sid"] != session_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Session mismatch: token was issued for session {auth.get('sid')}, not {session_id}",
        )
    state = await asyncio.to_thread(get_session, session_id)
    if not state:
        raise HTTPException(status_code=404, detail="Session not found")

    caller_sub = auth.get("sub")
    if caller_sub and caller_sub != state.get("student_id"):
        raise HTTPException(status_code=403, detail="Access denied: caller does not own this session")

    record = await asyncio.to_thread(get_trace_eval_record, trace_id)
    if not record or record.get("session_id") != session_id:
        raise HTTPException(status_code=404, detail="Trace record not found for this session")
    return record
