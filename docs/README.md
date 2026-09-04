# Eura Documentation

**Last updated:** April 5, 2026

Start with `CLAUDE.md` in the Mira root for dev conventions. This folder is organized by purpose:

---

## plans/ — What we're building

| Doc | Status | What it covers |
|-----|--------|---------------|
| **EURA_CLAUDE_CODE_PLAN.md** | Partially stale | The main plan. N0-N10 tracks. N0.1 (Modal migration) and EC2 sections are obsolete — CV runs in-process on Railway. Remaining tracks still reference-worthy. |
| **EURA_MASTER_PLAN.md** | Active (23/58 done) | Pipeline quality tasks from March audit. Remaining: scoring improvements, prompt quality, latency optimization. Do N9 (scoring unification) before touching these. |
| **EURA_STRATEGY_APRIL2026.md** | Active | Product strategy for TestFlight launch. |
| **FASHION_REASONING_ARCHITECTURE.md** | Active | How coaching scoring works. Lightweight scorer extracted from scoring.py, session outfit state, fashion reasoning prompt as center of gravity. Inspo card model (hybrid receipt/vision, async generation, Mart stand-ins). Conversational closet design. |
| **auth_social_login_plan.md** | Active | Google + Apple Sign-In implementation. DB columns exist (migration 026), routes partially built. |

---

## analysis/ — What we've assessed

| Doc | Status | What it covers |
|-----|--------|---------------|
| **EURA_PLAN_ANALYSIS.md** | Current | Task currency audit: which master plan tasks are done, stale, or blocked. Sub-plan decomposition (B through H). Dependency map. |
| **EURA_TECHNICAL_DEBT.md** | Partially stale | 25 debt items. ~12 fixed (circuit breaker, per-handler timeouts, mini intent, count query, controller split, unified extraction). ~13 remaining. Biggest: generation latency (N2), dual scoring (N9). |
| **EURA_PIPELINE_AUDIT.md** | Current | Pipeline-by-pipeline performance analysis. Drives MASTER_PLAN priorities. |
| **ARCHITECTURE_REVIEW_MARCH2026.md** | Current | Deep code audit of current architecture state. |
| **PRODUCT_AUDIT_MARCH_2026.md** | Current | Product capabilities, competitive positioning, cold-start analysis. |
| **POST_ONBOARDING_BRIDGE_UX_REPORT.md** | Current (has gaps) | Post-onboarding bridge flow UX review. Known gaps need polish before TestFlight. |
| **PRE_LAUNCH_AUDIT.md** | Historical | Security audit. All 13 blockers + 27 high-priority items fixed. Kept for audit trail. |

---

## reference/ — How things work

| Doc | What it explains |
|-----|-----------------|
| **ARCHITECTURE.md** | System architecture: backend, frontend, DB, APIs, voice, deployment |
| **OUTFIT_GENERATION_PIPELINE.md** | Generation flow: targets → retrieval → scoring → selection |
| **MIRA_FASHION_ANALYSIS_LOGIC.md** | Fashion intelligence: formality, vibes, color, scoring, preferences |
| **MIRA_STYLING_PROFILE_SYSTEM.md** | Style dials, color palette, Pinterest seeding, fit preferences |
| **MIRA_ENHANCED_ANCHOR_MODES.md** | Anchor selection: Statement/Base/Identity types, Safe/Elevated/Experimental directions |
| **EURA_DESIGN_DECISIONS.md** | UI/UX decisions: voice/text toggle, orb, controls |
| **EURA_INTERACTION_MODES.md** | Voice, auto-capture, text interaction mode specs |
| **MIRA_EXECUTIVE_CONTEXT.md** | High-level context for LLM-assisted planning |
| **LOCAL_SETUP.md** | Developer environment setup guide |

---

## archive/ — Done or superseded (16 files)

Historical docs kept for reference. Includes completed implementation plans, superseded roadmaps, and phase completion notes.

---

## Where to start

**Building something?** → `plans/EURA_CLAUDE_CODE_PLAN.md`
**Understanding what's left?** → `analysis/EURA_PLAN_ANALYSIS.md`
**Learning how things work?** → `reference/` + `CLAUDE.md` in Mira root
**Checking debt?** → `analysis/EURA_TECHNICAL_DEBT.md` (note: ~half fixed)
