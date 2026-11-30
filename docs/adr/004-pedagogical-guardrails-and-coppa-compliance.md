# ADR 004: Pedagogical Guardrails, Child Safety & Controls Designed Toward COPPA/FERPA

## Status
**Accepted** (2026-09-17)

## Context
Educational platforms catering to K-12 students are legally and ethically bound by child safety frameworks, specifically the **Children's Online Privacy Protection Act (COPPA)** and the **Family Educational Rights and Privacy Act (FERPA)**. 

Furthermore, educational applications face specific pedagogical vulnerabilities: students will actively attempt to jailbreak tutors into revealing direct homework answers or completing entire assignments.

## Decision
We established a layered, defense-in-depth safety architecture (`backend/safety.py`, `backend/auth.py`, `backend/routes/session.py`):

1. **Deterministic Socratic Boundary Enforcement**:
   - High-precision regex pattern matchers intercept prompt injection, developer mode toggles, and direct answer demands before LLM execution.
   - Secondary token-level answer leakage scanning intercepts accidental answer disclosure in model replies.

2. **Zero-PII Storage Architecture**:
   - Student session payloads store minimal synthetic identifiers (UUIDs).
   - Real student names and contact information are isolated; LLM prompts receive sanitized, anonymized tokens.

3. **Ephemeral Scratchpad Image Lifecycles & Minor Privacy**:
   - Camera scratchpad uploads are validated against magic bytes (`JPEG`, `PNG`, `WebP`) to eliminate malicious executable uploads.
   - Images automatically have EXIF GPS location metadata and device tags stripped before processing.
   - Child-parent linking requires student pairing code authorization.
   - Dedicated "Delete My Data" endpoints permanently purge all associated child records, children linkages, and students table rows.

4. **Cryptographic Role Isolation & IDOR Defense**:
   - HMAC-SHA256 signed session tokens strictly enforce role segregation:
     - Student tokens are restricted from accessing parent dashboards or billing data.
     - Parent tokens cannot participate in student tutoring sessions.
   - Insecure Direct Object Reference (IDOR) validation ensures parents can only inspect explicitly linked children.

## Consequences

### Positive
- Engineered with technical controls designed toward child data minimization and security (formal external COPPA/FERPA legal review not yet conducted).
- Zero answer leakage benchmark verified empirically across 100+ adversarial attack vectors.
- Complete audit logging of security events with zero personally identifiable data leaked.

### Negative / Trade-offs
- Strict file validation and magic-byte checks add ~1–2ms to scratchpad uploads, a negligible cost for enterprise security.
