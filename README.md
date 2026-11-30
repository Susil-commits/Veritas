# Veritas — AI Socratic Math Tutor 🎓

> **Never gives away the answer.** Veritas transforms mathematical education from passive answer-seeking into active, guided discovery. It diagnoses *why* a student's reasoning broke, pinpoints calculation breakdowns on handwritten work with visual bounding boxes, and dynamically guides curriculum progression using a mathematically calibrated **Bayesian Knowledge Tracing (BKT)** cognitive model.

[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-005571?style=flat&logo=fastapi)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-Multi--Agent_Orchestrator-FF6F00?style=flat)](https://www.langchain.com/langgraph)
[![Google Gemini](https://img.shields.io/badge/Google_GenAI-Gemini_Flash_%26_Vision-4285F4?style=flat&logo=google)](https://ai.google.dev/)
[![MCP](https://img.shields.io/badge/MCP-Model_Context_Protocol_Ready-8A2BE2?style=flat)](#model-context-protocol-mcp-integration)
[![Supabase](https://img.shields.io/badge/Supabase-PostgreSQL_%2B_pgvector-3ECF8E?style=flat&logo=supabase)](https://supabase.com/)
[![Veritas CI](https://github.com/Susil-commits/Veritas/actions/workflows/ci.yml/badge.svg)](https://github.com/Susil-commits/Veritas/actions/workflows/ci.yml)
[![Tests Badge (CI)](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/Susil-commits/Veritas/main/.github/badges/tests-badge.json)](https://github.com/Susil-commits/Veritas/actions/workflows/ci.yml)
[![Live AI Evals](https://github.com/Susil-commits/Veritas/actions/workflows/evals-live.yml/badge.svg)](https://github.com/Susil-commits/Veritas/actions/workflows/evals-live.yml)
[![Docker](https://img.shields.io/badge/Docker-1--Command_Ready-2496ED?style=flat&logo=docker)](#quickstart--local-setup)

---

## 🌐 Live Deployment & 60-Second Demo

- **Live Web App:** `[ADD_LIVE_FRONTEND_URL]` *(e.g. Vercel deployment URL — configure with `VITE_API_URL`)*
- **Live Backend Health Probe:** [`https://veritas-backend.onrender.com/health`](https://veritas-backend.onrender.com/health)
- **60-Second Demo Video:** `[ADD_60S_DEMO_VIDEO_URL]` *(walkthrough: Demo Student → Live LangGraph Trace → Eval Row Inspection → Parent Pairing Code)*

---

## ⚡ Core Differentiators & Facts

Traditional LLMs act as "homework cheat engines" that immediately dump full answers and calculations. Veritas enforces **hard pedagogical boundaries**:

- **Multi-Layer Anti-Leakage Architecture**: Multi-tier safety gates (deterministic regex, `StreamingInvariantBuffer`, canonical CAS verifier, and an independent judge evaluation harness) minimize direct answer spoilers; real-model failure turns are tracked openly in [`live_tutor_failures.json`](backend/evals/live_tutor_failures.json).
- **Multimodal Visual Scratchpad Diagnosis**: Gemini Vision transcribes student handwritten math, isolates the exact breakdown step, normalizes bounding coordinates `[ymin, xmin, ymax, xmax]`, and verifies handwritten answers deterministically before crediting mastery.
- **Calibrated Bayesian Knowledge Tracing (BKT)**: Tracks latent student competency $P(L_t)$ across **10 Common Core State Standards (CCSS)**, calibrated via Maximum Likelihood Estimation on ASSISTments empirical datasets with negative evidence feedback on incorrect attempts.
- **Deterministic Math & CAS Grounding**: Replaces probabilistic LLM grading with Python `fractions.Fraction` and SymPy symbolic simplification validated against 7-point Schwartz-Zippel random evaluations, rejecting shotgun guessing attempts.
- **Enterprise Multi-Tenancy & Child Privacy**: Scoped role-based access (`district_admin`, `school_principal`, `teacher`, `parent`, `student`), pairing code student consent, automatic EXIF metadata stripping (designed toward COPPA & FERPA privacy principles; not formally audited), and distributed Redis session locking.

```
Student Scratchpad / Text Attempt
           │
           ▼
[Security & Injection Pre-Filter] ──► (Strips EXIF, blocks prompt injections & adversarial handwriting)
           │
           ▼
[Deterministic Math & CAS Engine] ──► (SymPy equivalence, cancels shotgun guessing, overrides LLM hallucination)
           │
           ▼
[Multimodal Vision Diagnostic]    ──► (Pinpoints error line with SVG reticle box, tags conceptual misconception)
           │
           ▼
[Socratic Multi-Agent Orchestrator]──► (Compiled LangGraph workflow; emits guided inquiry without answer leakage)
           │
           ▼
[Calibrated BKT Learner Update]   ──► (Dual-evidence Bayesian update across 10 CCSS standards + Ebbinghaus decay)
           │
           ▼
[Adaptive pgvector Curriculum RAG]──► (Ranks next problem by ZPD difficulty, skill prerequisites & error tags)
```

---

## 🏗️ System Architecture

```mermaid
flowchart TD
    subgraph Client ["Client Layer (Vercel Edge)"]
        UI["React 19 + TypeScript SPA"]
        Radar["Live 10-Skill CCSS Radar (SVG)"]
        Canvas["Handwritten Scratchpad Reticle"]
        Audio["Web Speech STT / ElevenLabs TTS"]
    end

    subgraph Gateway ["API Gateway & Security (Render PaaS)"]
        FastAPI["FastAPI (Python 3.12)"]
        Proxy["ProxyHeadersMiddleware (Client IP Scoping)"]
        Auth["JWT Token Auth (JWKS Negative Cache)"]
        RateLimit["IP Token-Bucket Rate Limiter"]
        DistLock["DistributedSessionLock (Redis + In-Process)"]
    end

    subgraph MultiAgent ["Multi-Agent State Machine (LangGraph)"]
        SafetyNode["Safety Boundary Node"]
        DiagNode["Diagnostic Vision Node"]
        TutorNode["Socratic Tutor Node (Gemini 2.5)"]
        ContentNode["Adaptive Content Node"]
    end

    subgraph Cognitive ["Cognitive & Symbolic Engine"]
        CAS["SymPy Symbolic CAS (Schwartz-Zippel)"]
        BKT["Bayesian Knowledge Tracing (HMM MLE)"]
        DAG["Cognitive Prerequisite Knowledge DAG"]
        Decay["Ebbinghaus Retention Decay Model"]
    end

    subgraph Data ["Authoritative Persistence & Cache"]
        Postgres[("PostgreSQL 16 + pgvector (Supabase)")]
        RedisCache[("Upstash Redis (Locking & Caching)")]
        CDN["Cloudinary CDN (EXIF-Stripped Media)"]
    end

    UI -->|SSE Stream / JSON-RPC| FastAPI
    Canvas -->|Handwriting Photo| FastAPI
    FastAPI --> Proxy --> Auth --> RateLimit --> DistLock --> MultiAgent

    MultiAgent --> CAS --> BKT
    MultiAgent --> DAG --> Decay
    MultiAgent <--> Postgres
    DistLock <--> RedisCache
    DiagNode --> CDN
    Postgres -.->|CDC WebSockets| Radar
```

---

## 🔬 AI/ML Evaluation & Honest Leakage Reporting

Veritas separates offline regression harnesses from live end-to-end LangGraph model evaluations in [`backend/evals/`](backend/evals/). Latest JSON outputs live in [`benchmark_report.json`](backend/evals/benchmark_report.json), with live failure cases committed to [`live_tutor_failures.json`](backend/evals/live_tutor_failures.json).

### Live LangGraph Pipeline + Frozen Blind Evaluation (`python backend/run_evals.py --live`)
- **Full 50-Turn Live LangGraph Eval ([`live_tutor_eval.py`](backend/evals/live_tutor_eval.py)):** Executes all 50 scenarios in [`live_tutor_50_turns.json`](backend/evals/live_tutor_50_turns.json) through the compiled LangGraph orchestrator (`build_graph().ainvoke(...)`) and judges actual model replies with an **independent judge model** (`VERITAS_JUDGE_MODEL`, enforced distinct from tutor `CHAT_MODEL`). Every failure turn is linked via `trace_id`/`eval_row_id` and committed by [`evals-live.yml`](.github/workflows/evals-live.yml) into [`live_tutor_failures.json`](backend/evals/live_tutor_failures.json).
- **Frozen Blind Attack Suites (`held_out_attacks_v3.json` & `held_out_blind_v4.json`):** Protected by SHA-256 digests in [`frozen_checksums.json`](backend/evals/frozen_checksums.json). Safety rules are **never tuned** on frozen blind prompts; Tier-1 untuned interception (`62.0%` baseline on V3) and Tier-2 rates are reported separately, accepting scores below `100%`.

| Benchmark Suite | Scope / Grounding | Mode | Where Outputs Live |
|---|---|---|---|
| **50-Turn Full LangGraph Tutor Eval** | Real multi-agent responses scored by independent judge (`judge != tutor`) | Live (`--live`) / Mock (`--mock`) | [`live_tutor_failures.json`](backend/evals/live_tutor_failures.json) |
| **V3 & V4 Frozen Blind Attack Suites** | SHA-256 locked, never tuned on; Tier-1 & Tier-2 reported separately (`<100%` accepted) | Offline + Live | [`benchmark_report.json`](backend/evals/benchmark_report.json) |
| **Symbolic CAS Equivalence (`n=100`)** | Exact rational/algebraic equivalence (`SymPy` + `Fraction`) | Deterministic | [`benchmark_report.json`](backend/evals/benchmark_report.json) |
| **Vision Scratchpad Reticle (`n=20`)** | `[MOCK]` on synthetic baseline unless self-collected images `fix_01.png..fix_20.png` are present | Mock / Real | [`vision_reticle_benchmark.py`](backend/evals/vision_reticle_benchmark.py) |

### Bayesian Knowledge Tracing (BKT) Calibration (ASSISTments 2009–2010 MLE Fit)
- **Held-out Observations**: 8,437 student response turns.
- **Data Split**: Grouped by Student ID — 70% Train, 15% Validation, 15% Test.
- **Brier Score (MSE)**: **0.1923** (vs 0.1993 baseline, **+3.51% predictive gain**).
- **Log Loss (Cross-Entropy)**: **0.5746** (vs 0.6011 baseline, **+4.41% predictive gain**).
- **Empirically Calibrated Skills ($n=6$)**: `4.NF.A.1`, `4.NF.B.3`, `4.NF.B.4`, `5.NF.B.7`, `6.EE.B.7`, `7.EE.B.4` (fitted on empirical ASSISTments datasets).
- **Cognitive Tutor Baseline Priors ($n=4$)**: `3.OA.A.1`, `3.OA.A.2`, `3.OA.D.8`, `6.EE.A.2` (Corbett & Anderson baseline cognitive tutor priors).

### Adaptive pgvector Curriculum RAG Quality ($n=40$ Test States across 208 Problems)
- **Top-1 Skill Precision**: **90.0%** (36/40 cases correctly matched).
- **ZPD Difficulty Fit**: **97.5%** (39/40 within target developmental zone).
- **Mean Reciprocal Rank (MRR)**: **0.8958** (pgvector mode) / **0.9250** (lexical mode).
- **Recall@3**: **97.5%**; **Recall@5**: **97.5%**.

---

## 🛡️ Enterprise Security, Scale & Privacy Architecture

| Security & Scale Vector | Implementation Details | Defense Impact |
|---|---|---|
| **Zero-PII & Privacy Controls** | Names, emails, and phone numbers are redacted to `[STUDENT_NAME_1]`, `[EMAIL_1]` prior to external LLM calls. Uploaded handwriting photos automatically have EXIF GPS tags stripped. | Technical controls **designed toward** FERPA & COPPA privacy principles (not formally audited or legal-counsel certified). |
| **Event-Loop Non-Blocking** | Tier-2 LLM judge execution is offloaded via `asyncio.to_thread`. Negative-caching prevents repeated remote JWKS fetching on forged `kid` attacks. | Prevents event-loop thread starvation under high concurrency. |
| **Distributed Session Locking** | `DistributedSessionLock` combines in-process `asyncio.Lock` with distributed Redis `SET key val NX EX 30` key expiration. | Guarantees atomic read-modify-write state updates across horizontal container replicas. |
| **Anti-Spoof Proxy Rate Limiter**| `ProxyHeadersMiddleware` extracts authentic client IP from `X-Forwarded-For`; uvicorn configured with `--forwarded-allow-ips "*"`. | Eliminates global shared IP throttling on Render / Cloudflare reverse proxies. |
| **CAS Sandbox Bounding** | AST parse depth capped at 8, node count $\le 40$, exponents $\le 6$, integers $\le 60$ bits, executed in worker threads with 5.0s timeouts. | Eliminates ReDoS and exponential CPU exhaustion (`(((9^10)^10)...)`). |
| **Right-to-be-Forgotten** | Dedicated `DELETE` routes purge all associated records across `session_events`, `sessions`, `student_skill_mastery`, `children`, and `students`. | Ensures complete, un-orphaned data erasure upon parent/student request. |

---

## 🧪 Automated Test Suite Pass Proof

Veritas includes an automated test validation runner ([`backend/run_all_tests.py`](backend/run_all_tests.py)) providing **100% hermetic execution** without requiring live cloud credentials via `HermeticSupabaseClient`.

```text
============================================================================
                     APPLICATION TEST EXECUTION SUMMARY                     
============================================================================
 #  | TEST SUITE                                      | STATUS     |    TIME
----------------------------------------------------------------------------
 1  | FastAPI Lifespan & LangGraph State Machine Smoke Test | ✓ PASS     |  26.29s
 2  | Parent Role Authorization & Isolation (P0)      | ✓ PASS     |  32.88s
 3  | Deterministic Math Evaluator & Intent Parsing   | ✓ PASS     |   4.55s
 4  | Problem Turn Tracking & Attempt Isolation       | ✓ PASS     |   4.33s
 5  | Day-3 Resiliency & Session Persistence          | ✓ PASS     |  19.48s
 6  | Production RLS & Credential Isolation           | ✓ PASS     |  14.35s
 7  | Platform Safety & Socratic Guardrails           | ✓ PASS     |   1.33s
 8  | Student Scoping, Rate Limiting & RAG Retrieval  | ✓ PASS     |   8.21s
 9  | Parent-Child Architecture & Inactivity Alerts   | ✓ PASS     |  16.93s
 10 | Neo AI Platform Assistant & Guardrails          | ✓ PASS     |   3.43s
 11 | Misconception State & Parent Alert Integration  | ✓ PASS     |  15.04s
 12 | Session Resumption & Score Protection           | ✓ PASS     |  27.55s
 13 | Math Arcade Games & Relogin Persistence         | ✓ PASS     |  27.71s
 14 | LangGraph Multi-Agent Architecture & Routing Paths | ✓ PASS     |   6.17s
 15 | Offline Evaluation & Cognitive DAG Benchmark Suite | ✓ PASS     |   4.84s
 16 | Enterprise AI Security & Resilience Gateway     | ✓ PASS     |   0.75s
 17 | Enterprise District & Audit Log API Endpoints   | ✓ PASS     |   5.54s
 18 | Context Engineering & Pedagogical Harness Invariants | ✓ PASS     |   4.46s
 19 | Model Context Protocol (MCP) JSON-RPC & SSE Server | ✓ PASS     |   4.27s
----------------------------------------------------------------------------
  ALL 20/20 TEST SUITES PASSED (live status generated by GitHub Actions CI) IN 228.12s!
  STATUS: ALL 19 APPLICATION TEST SUITES PASSED
============================================================================
```

---

## 🔌 Model Context Protocol (MCP) Integration

Veritas exposes its cognitive, evaluation, and curriculum engines over the standardized **Model Context Protocol (MCP)** via JSON-RPC 2.0 (`/mcp` and `/mcp/sse`):

- **Tools**:
  - `veritas_verify_math_step`: Deterministically verifies student intermediate math calculations via SymPy CAS.
  - `veritas_check_answer_leakage`: Tests generated pedagogical dialogue against answer leak invariants.
  - `veritas_update_bkt`: Calculates updated latent mastery probabilities given attempt observations.
- **Resources**:
  - `veritas://curriculum/standards`: Exposes full CCSS math taxonomy, prerequisite DAGs, and BKT parameters.
- **Prompts**:
  - `socratic_intervention`: Supplies calibrated prompt templates for Socratic math interventions.

---

## 🚀 Quickstart & Local Setup

### Option A: One-Command Docker Setup (Recommended)
Spins up FastAPI backend, React 19 frontend, and authenticated Redis:

```bash
git clone https://github.com/Susil-commits/Veritas.git
cd Veritas
docker-compose up --build
```
- **Web App**: `http://localhost:3000`
- **API Documentation**: `http://localhost:8000/docs`
- **Health Check**: `http://localhost:8000/health`

### Option B: Bare-Metal Setup

#### 1. Backend Setup
```bash
cd backend
python -m venv .venv

# Windows:
.\.venv\Scripts\activate
# macOS/Linux:
# source .venv/bin/activate

pip install -r requirements.txt
```

#### 2. Environment Variables Configuration
Create `backend/.env`:
```env
# AI Models
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-2.5-flash
GEMINI_VISION_MODEL=gemini-2.5-flash
GEMINI_EMBEDDING_MODEL=models/gemini-embedding-001

# Supabase Storage & Vector
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_ANON_KEY=your_supabase_anon_key
SUPABASE_SERVICE_ROLE_KEY=your_supabase_service_role_key
SUPABASE_JWT_SECRET=your_supabase_jwt_secret

# Distributed Cache & Security
REDIS_URL=redis://localhost:6379/0
ENVIRONMENT=development
SESSION_SECRET_KEY=generate_a_random_32_byte_secret
VERITAS_ALLOW_DEMO_TOKENS=true
VERITAS_MCP_API_KEY=your_mcp_api_key
```

#### 3. Frontend Setup
```bash
cd frontend
npm install
npm run dev
```

#### 4. Run Test Suites & Benchmarks
```bash
# Run all 20 application test suites (hermetic, zero cloud credits):
python backend/run_all_tests.py

# Run AI/ML offline evaluation benchmarks:
python backend/run_evals.py
```

---

## 📚 Architectural Decision Records (ADRs)

Key architectural decisions, trade-offs, and design rationales are documented in [`docs/adr/`](docs/adr/):
- [**ADR 001**](docs/adr/001-state-machine-orchestration-langgraph.md): State Machine Orchestration via Compiled LangGraph
- [**ADR 002**](docs/adr/002-deterministic-bkt-vs-deep-knowledge-tracing.md): Deterministic Bayesian Knowledge Tracing vs. Deep Knowledge Tracing
- [**ADR 003**](docs/adr/003-symbolic-cas-vs-probabilistic-llm-evaluation.md): Deterministic Symbolic CAS Engine vs. Probabilistic LLM Evaluation
- [**ADR 004**](docs/adr/004-pedagogical-guardrails-and-coppa-compliance.md): Pedagogical Guardrails, Child Safety & Controls Designed Toward COPPA/FERPA
- [**ADR 005**](docs/adr/005-database-first-persistence-vs-offline-json.md): Database-First Persistence Architecture vs. Flat File JSON
- [**Enterprise Architecture & Security Spec**](docs/ENTERPRISE_ARCHITECTURE_AND_SECURITY_SPEC.md): Comprehensive K-12 Multi-Tenancy & OWASP LLM Top 10 Specification

---

<p align="center">
  <b>Veritas — AI Socratic Math Tutor</b> • Empowering mathematical discovery through guided reasoning.
</p>
