"""Student and user domain routes.

Provides endpoints for:
- Student mastery profile retrieval
- LLM session summary generation for dashboard
- User avatar upload with Cloudinary CDN fallback
- TTS voice proxy with ElevenLabs and browser synthesis fallback
- Student data purge (privacy / cleanup)
"""

import asyncio
import datetime
import base64
import io
import hashlib
import logging
import os
import time
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
import httpx
from pydantic import BaseModel, Field

from agents.content_agent import generate_session_summary
from auth import verify_session_token, verify_student_access
from bkt.tracker import get_all_skills
from session_manager import clear_student_misconceptions, evict_student_sessions, get_all_active_session_ids, get_session
from db.supabase_client import get_supabase
from rate_limiter import limiter
from routes.common import db_exec, _SESSION_SUMMARY_CACHE
from routes.games import _remove_student_game_records
from services.cloudinary_service import cloudinary_service

logger = logging.getLogger("veritas.student")

router = APIRouter(tags=["student"])


class AvatarUploadRequest(BaseModel):
    image: str = Field(min_length=1, max_length=8 * 1024 * 1024)
    user_id: Optional[str] = Field(default="user", max_length=128)


class ApproveParentRequest(BaseModel):
    parent_id: str = Field(min_length=1, max_length=64)


# ElevenLabs quota exhaustion state and audio bytes cache to save credits
_elevenlabs_exhausted_until: float = 0.0
_TTS_CACHE: dict[str, bytes] = {}


@router.get("/student/{student_id}/mastery")
async def get_mastery(
    student_id: str,
    auth_payload: dict = Depends(verify_student_access),
):
    """Get the full mastery state for a student (protected by scoped session token)."""
    supabase = get_supabase()
    result = await db_exec(
        supabase.table("student_skill_mastery")
        .select("*, skills(name, cc_standard, sequence_order)")
        .eq("student_id", student_id)
    )
    skills = get_all_skills()
    return {"student_id": student_id, "mastery": result.data, "all_skills": skills}


def _compute_streak_metrics(activity_dates: set[datetime.date], today: datetime.date | None = None) -> dict[str, int]:
    """Compute consecutive current and longest active day streaks from distinct dates."""
    import datetime as dt

    if not activity_dates:
        return {"current_streak_days": 0, "longest_streak_days": 0, "active_days_last_7": 0}

    ref_today = today or dt.datetime.now(dt.timezone.utc).date()
    sorted_days = sorted(activity_dates)

    # Longest consecutive run
    longest = 1
    run = 1
    for i in range(1, len(sorted_days)):
        if (sorted_days[i] - sorted_days[i - 1]).days == 1:
            run += 1
            longest = max(longest, run)
        else:
            run = 1

    # Current streak: active today or yesterday continuing backwards
    current = 0
    cursor = ref_today if ref_today in activity_dates else (
        ref_today - dt.timedelta(days=1) if (ref_today - dt.timedelta(days=1)) in activity_dates else None
    )
    while cursor is not None and cursor in activity_dates:
        current += 1
        cursor = cursor - dt.timedelta(days=1)

    cutoff_7 = ref_today - dt.timedelta(days=6)
    active_last_7 = sum(1 for d in activity_dates if d >= cutoff_7)
    return {
        "current_streak_days": current,
        "longest_streak_days": longest,
        "active_days_last_7": active_last_7,
    }


@router.get("/student/{student_id}/activity")
async def get_student_activity(
    student_id: str,
    auth_payload: dict = Depends(verify_student_access),
):
    """Return real daily practice streak telemetry derived from student sessions."""
    import datetime as dt

    supabase = get_supabase()
    dates: set[dt.date] = set()
    latest_ts: str | None = None

    try:
        res = await db_exec(
            supabase.table("sessions")
            .select("started_at")
            .eq("student_id", student_id)
            .order("started_at", desc=True)
            .limit(180)
        )
        for row in (res.data or []):
            raw_ts = row.get("started_at")
            if not raw_ts:
                continue
            if latest_ts is None:
                latest_ts = str(raw_ts)
            try:
                parsed = dt.datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
                dates.add(parsed.astimezone(dt.timezone.utc).date())
            except ValueError:
                pass
    except Exception as e:
        logger.debug("Activity sessions query fallback for %s: %s", student_id, e)

    # Also inspect active in-memory/disk sessions (covers guest/offline sessions)
    for sid in get_all_active_session_ids():
        sess = get_session(sid)
        if not sess or sess.get("student_id") != student_id:
            continue
        raw_updated = sess.get("updated_at") or sess.get("started_at") or sess.get("created_at")
        if raw_updated:
            try:
                parsed = dt.datetime.fromisoformat(str(raw_updated).replace("Z", "+00:00"))
                dates.add(parsed.astimezone(dt.timezone.utc).date())
                if latest_ts is None or str(raw_updated) > latest_ts:
                    latest_ts = str(raw_updated)
            except ValueError:
                pass

    metrics = _compute_streak_metrics(dates)
    return {
        "student_id": student_id,
        **metrics,
        "last_active_at": latest_ts,
    }


@router.get("/student/{student_id}/summary")
async def get_summary(
    student_id: str,
    session_id: str,
    auth_payload: dict = Depends(verify_student_access),
):
    """Generate an LLM session summary for teacher/parent dashboard (protected by scoped session token)."""
    supabase = get_supabase()

    session_owner = await db_exec(
        supabase.table("sessions")
        .select("id")
        .eq("id", session_id)
        .eq("student_id", student_id)
        .limit(1)
    )
    if not session_owner.data:
        raise HTTPException(status_code=404, detail="Session not found for this student")

    events = await db_exec(
        supabase.table("session_events")
        .select("*")
        .eq("session_id", session_id)
        .eq("student_id", student_id)
        .order("created_at")
    )

    # Skip LLM call if no events yet — student hasn't attempted any problem
    if not events.data:
        return {
            "summary": f"{student_id}'s session is just getting started! No problems have been attempted yet.",
            "events": [],
        }

    # Return cached summary if already generated for this session to save LLM quota
    if session_id in _SESSION_SUMMARY_CACHE:
        return {"summary": _SESSION_SUMMARY_CACHE[session_id], "events": events.data}

    # Check distributed Redis cache to prevent redundant LLM generation across restarts/devices
    cache_key = f"veritas:summary:{session_id}"
    try:
        from services.redis_service import redis_service
        cached_remote = redis_service.get_json(cache_key)
        if cached_remote and isinstance(cached_remote, dict) and "summary" in cached_remote:
            _SESSION_SUMMARY_CACHE[session_id] = cached_remote["summary"]
            return {"summary": cached_remote["summary"], "events": events.data}
    except Exception:
        pass

    student_row = await db_exec(supabase.table("students").select("name").eq("id", student_id).limit(1))
    mastery_rows = await db_exec(
        supabase.table("student_skill_mastery")
        .select("skill_id, mastery_prob")
        .eq("student_id", student_id)
    )
    mastery_state = {
        r["skill_id"]: float(r["mastery_prob"])
        for r in (mastery_rows.data or [])
        if r.get("skill_id") and r.get("mastery_prob") is not None
    }

    student_name = "Student"
    if student_row and hasattr(student_row, "data") and student_row.data:
        student_name = student_row.data[0].get("name") or "Student"
    summary = await asyncio.to_thread(
        generate_session_summary,
        student_name=student_name,
        problems_attempted=events.data or [],
        mastery_state=mastery_state,
        skill_params=get_all_skills(),
    )
    if summary:
        if len(_SESSION_SUMMARY_CACHE) > 100:
            _SESSION_SUMMARY_CACHE.pop(next(iter(_SESSION_SUMMARY_CACHE)))
        _SESSION_SUMMARY_CACHE[session_id] = summary
        try:
            from services.redis_service import redis_service
            redis_service.set_json(cache_key, {"summary": summary}, ex=86400 * 3)  # 3 days TTL
        except Exception:
            pass

    return {"summary": summary, "events": events.data}


@router.post("/user/avatar/upload")
async def upload_user_avatar(
    req: AvatarUploadRequest,
    authorization: Optional[str] = Header(None),
    x_session_token: Optional[str] = Header(None),
):
    """
    Upload a user profile avatar to Cloudinary CDN with automatic face-detection crop
    and WebP optimization. Falls back seamlessly to returning the input data if CDN is offline.
    """
    if not req.image or not req.image.strip():
        raise HTTPException(status_code=400, detail="Image data cannot be empty.")

    token = authorization.strip() if authorization else (x_session_token.strip() if x_session_token else "")
    if token.lower().startswith("bearer "):
        token = token.split(None, 1)[1]
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    payload = verify_session_token(token)
    caller_id = str(payload.get("sub") or "").strip()
    if not caller_id:
        raise HTTPException(status_code=401, detail="Authenticated subject is required")
    if len(req.image) > 8 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Avatar image is too large.")

    # Security: Ensure avatar is strictly a data:image base64 URI, never a local file path
    if not req.image.startswith("data:image/"):
        raise HTTPException(status_code=400, detail="Avatar image must be a valid base64 data:image URI.")

    try:
        header, b64_part = req.image.split(",", 1)
        mime_type = header.split(";")[0].replace("data:", "").strip()
        img_bytes = base64.b64decode(b64_part)
    except Exception:
        raise HTTPException(status_code=400, detail="Malformed base64 image data URI.")

    # Validate image format and magic bytes
    from safety import validate_image_upload, strip_image_exif
    validate_image_upload(img_bytes, content_type=mime_type, max_size_bytes=8 * 1024 * 1024)
    img_bytes = strip_image_exif(img_bytes)

    clean_user = caller_id
    limiter.enforce_cooldown(
        key=f"avatar_{clean_user}",
        cooldown_seconds=1.0,
        action="avatar upload",
        max_per_minute=20,
    )

    try:
        cdn_url = await asyncio.to_thread(
            cloudinary_service.upload_avatar,
            io.BytesIO(img_bytes),
            clean_user,
        )
        if cdn_url:
            return {
                "status": "ok",
                "avatar_url": cdn_url,
                "cdn": True,
            }
    except Exception as e:
        logger.warning(f"Avatar Cloudinary upload failed: {e}")

    return {
        "status": "fallback",
        "avatar_url": req.image,
        "cdn": False,
    }


@router.post("/tts")
async def text_to_speech(
    text: str = Query(..., min_length=1, max_length=2000),
    authorization: Optional[str] = Header(None),
    x_session_token: Optional[str] = Header(None),
):
    """Proxy ElevenLabs TTS to protect the API key with seamless fallback to browser synthesis on quota exhaustion."""
    global _elevenlabs_exhausted_until
    if not text or not text.strip():
        raise HTTPException(status_code=400, detail="Text cannot be empty for TTS synthesis.")

    token = authorization.strip() if authorization else (x_session_token.strip() if x_session_token else "")
    if token.lower().startswith("bearer "):
        token = token.split(None, 1)[1]
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    payload = verify_session_token(token)
    caller_id = str(payload.get("sub") or "").strip()
    if not caller_id:
        raise HTTPException(status_code=401, detail="Authenticated subject is required")
    limiter.enforce_cooldown(f"tts_{caller_id}", cooldown_seconds=1.0, action="TTS request", max_per_minute=30)

    # If quota was recently exhausted (within 1 hour), signal frontend to use browser speech synthesis cleanly
    now = time.time()
    if now < _elevenlabs_exhausted_until:
        return Response(
            content=b"",
            status_code=204,
            headers={"X-TTS-Fallback": "browser", "X-TTS-Reason": "quota_cached"}
        )

    api_key = os.getenv("ELEVENLABS_API_KEY")
    voice_id = os.getenv("ELEVENLABS_VOICE_ID", "cgSgspJ2msm6clMCkdW9")

    if not api_key:
        return Response(
            content=b"",
            status_code=204,
            headers={"X-TTS-Fallback": "browser", "X-TTS-Reason": "not_configured"}
        )

    clean_text = text.strip()[:500]
    tts_key = hashlib.md5(f"{voice_id}:{clean_text}".encode("utf-8")).hexdigest()
    if tts_key in _TTS_CACHE:
        return Response(content=_TTS_CACHE[tts_key], media_type="audio/mpeg", headers={"X-TTS-Source": "cache"})

    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
                headers={
                    "xi-api-key": api_key,
                    "Content-Type": "application/json",
                },
                json={
                    "text": clean_text,
                    "model_id": "eleven_multilingual_v2",
                    "voice_settings": {"stability": 0.5, "similarity_boost": 0.75},
                },
                timeout=15,
            )

        if resp.status_code in (401, 402, 429):
            # ElevenLabs monthly credits exhausted or unauthorized; remember for 1 hour and return 204 fallback cleanly
            _elevenlabs_exhausted_until = now + 3600
            logger.info("ElevenLabs quota exhausted or unauthorized (%d). Switching to browser speech synthesis.", resp.status_code)
            return Response(
                content=b"",
                status_code=204,
                headers={"X-TTS-Fallback": "browser", "X-TTS-Reason": "quota_exceeded" if resp.status_code != 401 else "unauthorized"}
            )

        if resp.status_code != 200:
            logger.warning("ElevenLabs TTS status %d: %s", resp.status_code, resp.text[:200])
            return Response(
                content=b"",
                status_code=204,
                headers={"X-TTS-Fallback": "browser", "X-TTS-Reason": f"status_{resp.status_code}"}
            )

        if len(_TTS_CACHE) > 100:
            _TTS_CACHE.pop(next(iter(_TTS_CACHE)))
        _TTS_CACHE[tts_key] = resp.content
        return Response(content=resp.content, media_type="audio/mpeg")
    except Exception as e:
        logger.warning("TTS request error: %s", e)
        return Response(
            content=b"",
            status_code=204,
            headers={"X-TTS-Fallback": "browser", "X-TTS-Reason": "network_error"}
        )


@router.delete("/student/{student_id}/data")
async def delete_student_data(
    student_id: str,
    auth_payload: dict = Depends(verify_student_access),
):
    """Purge a student's practice history, skill mastery profile, session logs, and local game cache (authenticated)."""
    supabase = get_supabase()
    try:
        evict_student_sessions(student_id)
        await db_exec(supabase.table("session_events").delete().eq("student_id", student_id))
        await db_exec(supabase.table("sessions").delete().eq("student_id", student_id))
        await db_exec(supabase.table("student_skill_mastery").delete().eq("student_id", student_id))
        await db_exec(supabase.table("student_game_progress").delete().eq("student_id", student_id))
        # Also remove local games_store.json entry so deleted scores don't reappear from file cache
        _remove_student_game_records(student_id)
        clear_student_misconceptions(student_id)
        # Purge child links and students profile row (designed toward FERPA/COPPA data deletion workflows)
        try:
            await db_exec(supabase.table("children").delete().eq("student_id", student_id))
        except Exception:
            pass
        try:
            await db_exec(supabase.table("students").delete().eq("id", student_id))
        except Exception:
            pass
        await asyncio.to_thread(cloudinary_service.delete_student_assets, student_id)
        return {"status": "ok", "message": "Student practice sessions, events, skill mastery profile, game records, and student profile purged."}
    except Exception as e:
        raise HTTPException(500, detail=f"Failed to purge student data: {e}")


@router.post("/student/{student_id}/pairing-code")
async def create_pairing_code(
    student_id: str,
    auth_payload: dict = Depends(verify_student_access),
):
    """Issue a server-generated 8-character pairing code with 15-minute TTL for parent linking."""
    from services.pairing_service import generate_pairing_code
    code_info = generate_pairing_code(student_id)
    return {"status": "ok", **code_info}


@router.post("/student/{student_id}/approve-parent")
async def approve_parent_link(
    student_id: str,
    req: ApproveParentRequest,
    auth_payload: dict = Depends(verify_student_access),
):
    """Student explicitly confirms and approves a pending parent account link."""
    supabase = get_supabase()
    parent_id = req.parent_id.strip()

    # 1. Update in Supabase children table
    try:
        await db_exec(
            supabase.table("children")
            .update({"verified": True, "status": "active"})
            .eq("student_id", student_id)
            .eq("parent_id", parent_id)
        )
    except Exception as e:
        logger.info(f"Supabase child link approval fallback: {e}")

    # 2. Update in fallback JSON store and Redis
    from routes.parent import _approve_fallback_child
    await asyncio.to_thread(_approve_fallback_child, parent_id, student_id)

    return {
        "status": "ok",
        "message": f"Parent link {parent_id} approved successfully",
        "student_id": student_id,
        "parent_id": parent_id,
        "verified": True,
        "link_status": "active",
    }


@router.get("/student/{student_id}/pending-parents")
async def get_pending_parents(
    student_id: str,
    auth_payload: dict = Depends(verify_student_access),
):
    """List all parent link requests pending student consent."""
    supabase = get_supabase()
    pending = []
    try:
        res = await db_exec(
            supabase.table("children")
            .select("parent_id, status, verified, created_at")
            .eq("student_id", student_id)
            .eq("status", "pending_consent")
        )
        if res.data:
            pending = res.data
    except Exception:
        pass

    # Fallback store
    from routes.parent import CHILDREN_FALLBACK_FILE
    if not pending and CHILDREN_FALLBACK_FILE.exists():
        try:
            import json
            with open(CHILDREN_FALLBACK_FILE, "r", encoding="utf-8") as f:
                records = json.load(f)
            pending = [
                {"parent_id": r["parent_id"], "status": r.get("status", "pending_consent"), "verified": r.get("verified", False)}
                for r in records
                if r.get("student_id") == student_id and (r.get("verified") is False or r.get("status") == "pending_consent")
            ]
        except Exception:
            pass

    return {"status": "ok", "student_id": student_id, "pending_parents": pending}
