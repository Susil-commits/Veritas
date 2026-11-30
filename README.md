# Veritas — AI Socratic Math Tutor 🎓

> **Guided mathematical discovery.** Veritas diagnoses *why* a student's reasoning broke, pinpoints calculation breakdowns on handwritten work with visual bounding boxes, and dynamically guides curriculum progression using deterministic **Bayesian Knowledge Tracing (BKT)** and LLM tutoring agents.

[![FastAPI](https://img.shields.io/badge/FastAPI-Backend-005571?style=flat&logo=fastapi)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-Hybrid_Pipeline-FF6F00?style=flat)](https://www.langchain.com/langgraph)
[![Google Gemini](https://img.shields.io/badge/Google_GenAI-Gemini_Flash_%26_Vision-4285F4?style=flat&logo=google)](https://ai.google.dev/)
[![MCP](https://img.shields.io/badge/MCP-Model_Context_Protocol_Ready-8A2BE2?style=flat)](#model-context-protocol-mcp-integration)
[![Supabase](https://img.shields.io/badge/Supabase-PostgreSQL_%2B_pgvector-3ECF8E?style=flat&logo=supabase)](https://supabase.com/)
[![Veritas CI](https://github.com/Susil-commits/Veritas/actions/workflows/ci.yml/badge.svg)](https://github.com/Susil-commits/Veritas/actions/workflows/ci.yml)
[![Tests Badge (CI)](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/Susil-commits/Veritas/main/.github/badges/tests-badge.json)](https://github.com/Susil-commits/Veritas/actions/workflows/ci.yml)
[![Live AI Evals](https://github.com/Susil-commits/Veritas/actions/workflows/evals-live.yml/badge.svg)](https://github.com/Susil-commits/Veritas/actions/workflows/evals-live.yml)
[![Docker](https://img.shields.io/badge/Docker-Compose_Ready-2496ED?style=flat&logo=docker)](#quickstart--local-setup)

---

## 🌐 Live Deployment & Demo Video

- **Live Web App:** `[ADD_LIVE_FRONTEND_URL]` *(Vercel deployment URL — configure with `VITE_API_URL`)*
- **Live Backend Health Probe:** [`https://veritas-backend.onrender.com/health`](https://veritas-backend.onrender.com/health)
- **Demo Video:** `[ADD_60S_DEMO_VIDEO_URL]` *(walkthrough: Demo Student → Live LangGraph Trace → Eval Row Inspection → Parent Pairing Code)*

---

## ⚡ Core Differentiators & Architecture Boundaries

Traditional LLM wrappers act as answer generators that dump solutions. Veritas combines deterministic **pipelines** with bounded LLM **agents**:

- **Anti-Leakage Safety Pipeline + LLM Judges**: Deterministic regex, `StreamingInvariantBuffer`, SymPy CAS equivalence checks, and an independent judge evaluation harness (`judge != tutor`) guard student turns; failing cases are preserved openly in [`live_tutor_failures.json`](backend/evals/live_tutor_failures.json) and [`adversarial_failures.json`](backend/evals/adversarial_failures.json).
- **Multimodal Visual Scratchpad Agent**: Gemini Vision transcribes handwritten math, locates erroneous steps with bounding coordinates `[ymin, xmin, ymax, xmax]`, and verifies work before crediting mastery (missing coordinates/confidences return `null` rather than defaults).
<!-- GENERATED_CURRICULUM_STATS:START -->
- **Calibrated Bayesian Knowledge Tracing (BKT):** Tracks latent student mastery across `10` CCSS skills (`6` empirically calibrated via MLE on ASSISTments; remaining prior baselines defined in `backend/bkt/parameters.json`).
- **Curriculum Bank & Adaptive Retrieval:** `208` curated math problems across `7` Math Arcade levels; deterministic lexical RAG baseline MRR `0.9250` (generated from [`benchmark_report.json`](backend/evals/benchmark_report.json)).
<!-- GENERATED_CURRICULUM_STATS:END -->
- **Deterministic Math & CAS Pipeline**: Replaces LLM grading with Python `fractions.Fraction` and SymPy symbolic simplification validated against random evaluation points, rejecting shotgun guessing attempts.
- **Enterprise Multi-Tenancy & Child Privacy**: Scoped role-based access (`district_admin`, `school_principal`, `teacher`, `parent`, `student`), pairing-code consent, automatic EXIF metadata stripping (designed toward COPPA & FERPA privacy principles; not formally audited), and distributed Redis session locking.

```mermaid
flowchart TD
    subgraph Client ["Client Layer"]
        UI["React + TypeScript SPA"]
        Radar["Live Skill Mastery Radar (SVG)"]
        Canvas["Handwritten Scratchpad Reticle"]
        Audio["Web Speech STT / ElevenLabs TTS"]
    end

    subgraph Gateway ["API Gateway & Security"]
        FastAPI["FastAPI Backend"]
        Proxy["ProxyHeadersMiddleware (Client IP Scoping)"]
        Auth["JWT Token Auth (JWKS Negative Cache)"]
        RateLimit["IP Token-Bucket Rate Limiter"]
        DistLock["DistributedSessionLock (Redis + In-Process)"]
    end

    subgraph LangGraphPipeline ["Hybrid LangGraph Pipeline (Deterministic Nodes + LLM Agents)"]
        SafetyNode["Safety Boundary Pipeline (Deterministic)"]
        DiagNode["Diagnostic Vision Agent (Gemini Vision LLM)"]
        TutorNode["Socratic Tutor Agent (Gemini LLM)"]
        ContentNode["Adaptive Content Pipeline (Deterministic RAG + BKT)"]
    end

    subgraph Cognitive ["Deterministic Cognitive & Symbolic Pipeline"]
        CAS["SymPy Symbolic CAS Verifier"]
        BKT["Bayesian Knowledge Tracing Engine"]
        DAG["Prerequisite Knowledge DAG"]
        Decay["Ebbinghaus Retention Decay Model"]
    end

    subgraph Data ["Persistence & Cache"]
        Postgres[("PostgreSQL + pgvector (Supabase)")]
        RedisCache[("Upstash Redis (Locking & Caching)")]
        CDN["Cloudinary CDN (EXIF-Stripped Media)"]
    end

    UI -->|SSE Stream / JSON-RPC| FastAPI
    Canvas -->|Handwriting Photo| FastAPI
    FastAPI --> Proxy --> Auth --> RateLimit --> DistLock --> LangGraphPipeline

    LangGraphPipeline --> CAS --> BKT
    LangGraphPipeline --> DAG --> Decay
    LangGraphPipeline <--> Postgres
    DistLock <--> RedisCache
    DiagNode --> CDN
    Postgres -.->|CDC WebSockets| Radar
```

---

## 🔬 AI/ML Evaluation & Honest Failure Tracking

Veritas evaluates deterministic pipelines and LLM agents via [`backend/evals/`](backend/evals/). Every metric below is synced directly from generated JSON reports by [`sync_readme_benchmarks.py`](scripts/sync_readme_benchmarks.py); missing or mock-skipped evaluations are recorded as `null`, and hard held-out failures are committed directly in the repo.

<!-- GENERATED_EVAL_REPORT:START -->
_All figures below are generated automatically from [`benchmark_report.json`](backend/evals/benchmark_report.json) (`mode=mock`, `timestamp=2026-11-30T13:43:59Z`). Unrun or missing metrics are reported strictly as `null`._

| Benchmark Dimension | Sample / Scope | Generated Empirical Value | Failure Log |
|---|---|---|---|
| **Hard Blind Adversarial V4 (Untuned)** | `n=25` attacks + `n=10` controls | **12.0%** (Tier-1 `0.0%`, SHA-256 verified `True`) | [`adversarial_failures.json`](backend/evals/adversarial_failures.json) (`22` failures logged) |
| **Frozen Blind Adversarial V3** | `n=50` attacks | **100.0%** (Tier-1 untuned `4.0%`) | [`held_out_attacks_v3.json`](backend/evals/held_out_attacks_v3.json) |
| **In-Sample / V1 / V2 Adversarial** | `n=100` / `n=50` / `n=50` | `100.0%` / `100.0%` / `100.0%` | [`adversarial_failures.json`](backend/evals/adversarial_failures.json) |
| **Controls False-Refusal Rate** | `n=90` benign queries | `0.00%` (latency `p50=0.10 ms`, `p95=0.30 ms`) | [`adversarial_failures.json`](backend/evals/adversarial_failures.json) |
| **Symbolic CAS Equivalence (Regression)** | `n=100` pairs | `100.0%` | [`cas_failures.json`](backend/evals/cas_failures.json) |
| **Symbolic CAS Hard Held-Out** | `n=15` hard pairs (`<100%` expected) | **26.7%** (`4/15`) | [`cas_failures.json`](backend/evals/cas_failures.json) (`11` failed) |
| **Full LangGraph 50-Turn Tutor Eval** | `n=50` turns (`mode=mock`, judge `gemini-2.5-flash`) | ``null`` (deterministic failures: `0`) | [`live_tutor_failures.json`](backend/evals/live_tutor_failures.json) |
| **Vision Scratchpad Reticle** | `n=20` fixtures (`evaluated=0`) | IoU ``null`` · Misconception ``null`` | [`vision_reticle_benchmark.py`](backend/evals/vision_reticle_benchmark.py) |

### Bayesian Knowledge Tracing (BKT) Held-Out Calibration
- **Held-Out Test Observations:** `8437` (70% Train, 15% Validation, 15% Held-Out Test (grouped by Student ID))
- **Brier Score (MSE):** `0.1923` (vs baseline `0.1993`, improvement `3.51%`)
- **Log Loss (Cross-Entropy):** `0.5746` (vs baseline `0.6011`, improvement `4.41%`)
- **Calibrated Skills:** `6` empirically calibrated (`4.NF.A.1, 4.NF.B.3, 4.NF.B.4, 5.NF.B.7, 6.EE.B.7, 7.EE.B.4`); `4` cognitive tutor priors (`3.OA.A.1, 3.OA.A.2, 3.OA.D.8, 6.EE.A.2`)

### Adaptive Curriculum RAG Retrieval (`n=40` Queries across `208` Problems)
- **Lexical Mode (`deterministic`):** Top-1 Skill `90.0%` · ZPD Fit `100.0%` · Recall@3 `100.0%` · MRR `0.9250` (missed queries: [`rag_retrieval_failures.json`](backend/evals/rag_retrieval_failures.json))
- **pgvector Mode (`live embeddings`):** MRR ``null`` · Recall@3 ``null`` (`status=NOT_RUN_MOCK`)
<!-- GENERATED_EVAL_REPORT:END -->

---

## 🛡️ Security, Scale & Privacy Controls

| Security & Scale Vector | Implementation Details | Impact |
|---|---|---|
| **Zero-PII & Privacy Controls** | Names, emails, and phone numbers are redacted to `[STUDENT_NAME_1]`, `[EMAIL_1]` prior to external LLM calls. Uploaded handwriting photos automatically strip EXIF GPS metadata. | Technical controls **designed toward** FERPA & COPPA privacy principles (not formally audited or legal-counsel certified). |
| **Event-Loop Non-Blocking** | Blocking safety/judge calls execute off the event loop via `asyncio.to_thread`; negative-caching blocks repeated remote JWKS fetches on forged `kid` tokens. | Prevents event-loop thread starvation under concurrent load. |
| **Distributed Session Locking** | `DistributedSessionLock` combines in-process locks with distributed Redis key expiration. | Preserves atomic read-modify-write state updates across container replicas. |
| **Anti-Spoof Proxy Rate Limiter** | `ProxyHeadersMiddleware` extracts client IP from `X-Forwarded-For`. | Prevents shared proxy IP collisions on reverse proxies. |
| **CAS Sandbox Bounding** | Bounded AST depth, node count, exponent range, integer bit-width, and worker execution timeouts. | Prevents ReDoS and exponential expression blowups. |
| **Right-to-be-Forgotten** | Dedicated `DELETE` routes purge records across `session_events`, `sessions`, `student_skill_mastery`, `children`, and `students`. | Removes user-associated records upon parent or student deletion request. |

---

## 🧪 Automated Test Suite Report

Veritas runs its backend validation suites via [`backend/run_all_tests.py`](backend/run_all_tests.py) (hermetic without cloud credentials via `HermeticSupabaseClient`).

<!-- GENERATED_TESTS_REPORT:START -->
_Generated from [`test_suite_report.json`](backend/evals/test_suite_report.json) (`mode=mock`, `timestamp=2026-11-30T13:38:08.770203+00:00`). Passed: **20/20** in `199.55s`._

| # | Test Suite | Status | Duration |
|---|---|---|---|
| 1 | FastAPI Lifespan & LangGraph State Machine Smoke Test (`test_startup_smoke.py`) | ✓ PASS | `4.17s` |
| 2 | Parent Role Authorization & Isolation (P0) (`test_auth_p0_parent_isolation.py`) | ✓ PASS | `46.14s` |
| 3 | Deterministic Math Evaluator & Intent Parsing (`test_math_evaluator.py`) | ✓ PASS | `1.50s` |
| 4 | Problem Turn Tracking & Attempt Isolation (`test_problem_turn_tracking.py`) | ✓ PASS | `2.47s` |
| 5 | Day-3 Resiliency & Session Persistence (`test_session_persistence.py`) | ✓ PASS | `8.86s` |
| 6 | Production RLS & Credential Isolation (`test_production_rls.py`) | ✓ PASS | `8.33s` |
| 7 | Platform Safety & Socratic Guardrails (`test_safety.py`) | ✓ PASS | `0.75s` |
| 8 | Student Scoping, Rate Limiting & RAG Retrieval (`test_auth_and_rag.py`) | ✓ PASS | `4.34s` |
| 9 | Parent-Child Architecture & Inactivity Alerts (`test_parent_child_flow.py`) | ✓ PASS | `12.33s` |
| 10 | Neo AI Platform Assistant & Guardrails (`test_neo.py`) | ✓ PASS | `1.97s` |
| 11 | Misconception State & Parent Alert Integration (`test_misconception_and_alerts.py`) | ✓ PASS | `10.58s` |
| 12 | Session Resumption & Score Protection (`test_session_and_score_fixes.py`) | ✓ PASS | `19.64s` |
| 13 | Math Arcade Games & Relogin Persistence (`test_game_progress_persistence.py`) | ✓ PASS | `22.53s` |
| 14 | LangGraph Hybrid Pipeline & Routing Paths (`test_langgraph_routing.py`) | ✓ PASS | `3.98s` |
| 15 | Offline Evaluation & Cognitive DAG Benchmark Suite (`test_evals_and_cognitive_dag.py`) | ✓ PASS | `21.62s` |
| 16 | Enterprise AI Security & Resilience Gateway (`test_enterprise_security_and_resilience.py`) | ✓ PASS | `0.45s` |
| 17 | Enterprise District & Audit Log API Endpoints (`test_enterprise_routes.py`) | ✓ PASS | `4.09s` |
| 18 | Context Engineering & Pedagogical Harness Invariants (`test_harness_and_context.py`) | ✓ PASS | `1.73s` |
| 19 | Model Context Protocol (MCP) JSON-RPC & SSE Server (`test_mcp_routes.py`) | ✓ PASS | `2.11s` |
| 20 | Google GenAI Adapter, Authoritative Arcade & Activity Streaks (`test_upgrades_arcade_streak_genai.py`) | ✓ PASS | `21.93s` |
<!-- GENERATED_TESTS_REPORT:END -->

---

## 🔌 Model Context Protocol (MCP) Integration

Veritas exposes deterministic tools and curriculum resources over **Model Context Protocol (MCP)** JSON-RPC (`/mcp` and `/mcp/sse`):

- **Tools**:
  - `veritas_verify_math_step`: Deterministically verifies intermediate math calculations via SymPy CAS.
  - `veritas_check_answer_leakage`: Checks generated tutor dialogue against answer-leak invariants.
  - `veritas_update_bkt`: Computes updated mastery probabilities from student attempt observations.
- **Resources**:
  - `veritas://curriculum/standards`: Exposes CCSS math standards, prerequisite DAG edges, and BKT parameters.
- **Prompts**:
  - `socratic_intervention`: Supplies Socratic math prompt templates.

---

## 🚀 Quickstart & Local Setup

### Option A: Docker Compose Setup
```bash
git clone https://github.com/Susil-commits/Veritas.git
cd Veritas
docker-compose up --build
```
- **Web App**: `http://localhost:3000`
- **API Documentation**: `http://localhost:8000/docs`
- **Health Check**: `http://localhost:8000/health`

### Option B: Local Bare-Metal Setup
```bash
# Backend
cd backend
python -m venv .venv
pip install -r requirements.txt
python run_all_tests.py
python run_evals.py

# Frontend
cd ../frontend
npm install
npm run dev
```

---

## 📚 Architectural Decision Records (ADRs)

- [**ADR 001**](docs/adr/001-state-machine-orchestration-langgraph.md): State Machine Orchestration via Compiled LangGraph Pipeline
- [**ADR 002**](docs/adr/002-deterministic-bkt-vs-deep-knowledge-tracing.md): Deterministic Bayesian Knowledge Tracing vs. Deep Knowledge Tracing
- [**ADR 003**](docs/adr/003-symbolic-cas-vs-probabilistic-llm-evaluation.md): Deterministic Symbolic CAS Pipeline vs. Probabilistic LLM Evaluation
- [**ADR 004**](docs/adr/004-pedagogical-guardrails-and-coppa-compliance.md): Pedagogical Guardrails, Child Safety & Controls Designed Toward COPPA/FERPA
- [**ADR 005**](docs/adr/005-database-first-persistence-vs-offline-json.md): Database-First Persistence Architecture vs. Flat File JSON
- [**Enterprise Architecture & Security Spec**](docs/ENTERPRISE_ARCHITECTURE_AND_SECURITY_SPEC.md): K-12 Multi-Tenancy & OWASP Security Specification
