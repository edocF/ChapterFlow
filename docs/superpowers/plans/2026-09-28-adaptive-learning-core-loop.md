# Adaptive Learning Core Loop Implementation Plan

> 历史候选方案，已被替代（2026-11-29）：当前基于 nanobot Harness 开发，不实施本文件的独立学习循环。当前方向见 [底座设计](../specs/2026-11-29-nanobot-chapterflow-foundation-design.md)。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a headless, testable learning loop that turns a topic and goal into a diagnostic, creates one chapter at a time, records explicit learning evidence, adapts the next chapter, and completes only when both coverage and mastery gates pass.

**Architecture:** The loop is a bounded state machine: it advances automatically only until it needs user input, then stops. Model-powered capabilities sit behind narrow tool interfaces; they may propose goal-map changes, evaluations, decisions, and chapters, but deterministic guards validate every proposal before state is saved. State is persisted as a versioned learning session so retries, duplicate submissions, and concurrent updates are controlled.

**Tech Stack:** Python 3.12, Pydantic 2, FastAPI, built-in SQLite, pytest, Ruff

**Spec:** `docs/superpowers/specs/2026-09-28-adaptive-interactive-ebook-agent-mvp-design.md`

## Global Constraints

- Generate only the current chapter; never pre-generate the full book.
- Keep content coverage state separate from learner mastery state.
- Use only explicit evidence in the MVP: answers, artifacts, hints, retries, confidence, difficulty, and text feedback.
- The Agent owns the next learning step; user feedback informs but does not directly overwrite the decision.
- A chapter targets 20～25 minutes, with 2～3 teaching sections, typically 2～4 useful visuals, 3～5 evidence-producing interactions, and one synthesis task.
- Completion requires all core goal nodes covered, all core nodes verified as mastered, and a passed final synthesis task with no blocking gap.
- Do not execute arbitrary HTML, JavaScript, or model-generated component code.
- This plan covers the headless learning loop and a minimal HTTP boundary. Browser UI, real image generation, audio, video, authentication, billing, and analytics require later plans.

## Review Focus

- A duplicate diagnostic or chapter submission returns the original result and does not append evidence twice; pinned in Task 2 and Task 7 tests.
- An event submitted in the wrong loop stage is rejected without changing saved state; pinned in Task 1 and Task 7 tests.
- Two writers using the same session version cannot silently overwrite each other; pinned in Task 2 tests.
- Invalid or incomplete structured output from a model tool does not enter persisted state; pinned in Task 3 and Task 6 tests.
- A low-confidence open-answer evaluation cannot mark a core node as verified mastery or complete the session; pinned in Task 5 and Task 7 tests.

---

## Design Order

The product is designed in this order:

1. **Loop:** define the stops, transitions, and completion gate.
2. **Tools:** identify the capability required at each transition.
3. **State:** retain only the information the loop and tools must read or update.

The code is implemented in a different order: domain state first, because every tool and transition must compile against the same contracts.

## Core Loop

```text
CREATE SESSION
  → DRAFT GOAL MAP
  → CREATE DIAGNOSTIC
  → WAIT FOR DIAGNOSTIC ANSWERS
  → EVALUATE DIAGNOSTIC
  → REFINE GOAL MAP + MASTERY
  → CHOOSE NEXT ACTION
  → GENERATE ONE CHAPTER
  → WAIT FOR CHAPTER SUBMISSION
  → EVALUATE EXPLICIT EVIDENCE
  → UPDATE GOAL MAP + MASTERY
  → CHECK COMPLETION
      ├─ complete → GENERATE COMPLETION SUMMARY → END
      └─ continue → CHOOSE NEXT ACTION → GENERATE ONE CHAPTER → WAIT
```

The loop never runs indefinitely. It stops at `AWAITING_DIAGNOSTIC`, `AWAITING_CHAPTER_SUBMISSION`, `COMPLETED`, or `NEEDS_REVIEW`.

## Tool Boundaries

| Tool | Reads | Produces | May mutate persisted state? |
|---|---|---|---|
| `GoalMapTool` | Topic, goal, existing map, evidence summary | Initial map or validated map patch | No |
| `DiagnosticTool` | Goal and initial map | Diagnostic interactions | No |
| `AssessmentTool` | Interactions, answers, hints, retries, confidence, feedback | Evidence assessments and proposed mastery changes | No |
| `DecisionTool` | Goal map, mastery, recent evidence, prior strategies | One allowed next action plus reason | No |
| `ResearchTool` | Chapter target and factual claims to verify | Sources and uncertainty notes | No |
| `ChapterTool` | State snapshot, decision, sources | One structured chapter | No |
| `CompletionPolicy` | Goal map, mastery, final synthesis evidence | Deterministic complete/continue result | No |
| `LearningLoop` | Current session and one user event | Validated next session version and response | Yes, through repository |

Model-backed tools only propose structured results. `LearningLoop` validates allowed actions and invariants, applies changes, and saves the new version atomically.

## File Map

```text
pyproject.toml                              Project metadata and test/lint configuration
src/chapterflow/domain/models.py           State, goal-map, chapter, interaction, and evidence models
src/chapterflow/domain/events.py           User events and loop result types
src/chapterflow/domain/policies.py         Transition, mastery, and completion guards
src/chapterflow/ports/tools.py              Model/research capability protocols
src/chapterflow/ports/repository.py         Learning-session repository protocol
src/chapterflow/adapters/sqlite_repo.py     Versioned SQLite persistence and idempotency
src/chapterflow/adapters/scripted_tools.py  Deterministic tools for tests and local demo
src/chapterflow/application/learning_loop.py Core state machine and mutation boundary
src/chapterflow/api/app.py                  Minimal HTTP endpoints
tests/domain/test_models.py                 Domain invariant tests
tests/domain/test_policies.py               Transition and completion tests
tests/adapters/test_sqlite_repo.py          Persistence, concurrency, and idempotency tests
tests/application/test_learning_loop.py     Full adaptation-loop tests
tests/api/test_api.py                       HTTP contract tests
```

### Task 1: Domain State and Loop Contracts

**Files:**
- Create: `pyproject.toml`
- Create: `src/chapterflow/domain/models.py`
- Create: `src/chapterflow/domain/events.py`
- Create: `tests/domain/test_models.py`

**Interfaces:**
- Consumes: None.
- Produces: `LearningSession`, `GoalMap`, `GoalNode`, `Evidence`, `Chapter`, `Interaction`, `NextAction`, `LoopStage`, `StartLearning`, `SubmitDiagnostic`, `SubmitChapter`, and `LoopResult`.

- [ ] **Step 0: Initialize version control if the workspace is still unversioned**

  Run: `git init` only when `git rev-parse --is-inside-work-tree` fails.  
  Expected: the workspace becomes a Git work tree; do not replace or reinitialize an existing repository.

- [ ] **Step 1: Write failing domain invariant tests**

  Add tests named `test_content_and_mastery_are_independent`, `test_chapter_rejects_interaction_count_outside_three_to_five`, `test_chapter_rejects_multiple_core_targets`, and `test_event_requires_session_version`. Assert Pydantic validation fails for invalid input and preserves separate valid states.

- [ ] **Step 2: Run the domain tests and verify failure**

  Run: `pytest tests/domain/test_models.py -v`  
  Expected: FAIL because the domain package does not exist.

- [ ] **Step 3: Implement the domain contracts**

  In `models.py`, define:

  - `LoopStage`: `AWAITING_DIAGNOSTIC`, `AWAITING_CHAPTER_SUBMISSION`, `COMPLETED`, `NEEDS_REVIEW`.
  - `ContentStatus`: `UNCOVERED`, `EXPLAINED`, `PRACTICED`, `VERIFIED`.
  - `MasteryStatus`: `UNKNOWN`, `LEARNING`, `BASIC`, `VERIFIED`.
  - `NextActionKind`: `ADVANCE`, `REEXPLAIN`, `PRACTICE`, `BACKFILL_PREREQUISITE`, `SKIP_VERIFIED`, `SYNTHESIZE`.
  - `LearningSession` with `id`, `version`, `topic`, `learning_goal`, `stage`, `goal_map`, `evidence`, `chapter_history`, `current_chapter`, `latest_decision`, and `processed_event_ids`.
  - Discriminated chapter blocks for prose, image, single/multiple choice, short answer, ordering/matching, synthesis task, summary, feedback, and sources. No arbitrary HTML block exists.

  In `events.py`, define versioned commands and `LoopResult(session, client_view, replayed=False)`.

- [ ] **Step 4: Run domain tests**

  Run: `pytest tests/domain/test_models.py -v`  
  Expected: PASS.

- [ ] **Step 5: Commit the domain contracts**

  Run: `git add pyproject.toml src/chapterflow/domain tests/domain/test_models.py && git commit -m "feat: define adaptive learning domain contracts"`

### Task 2: Versioned Session Repository

**Files:**
- Create: `src/chapterflow/ports/repository.py`
- Create: `src/chapterflow/adapters/sqlite_repo.py`
- Create: `tests/adapters/test_sqlite_repo.py`

**Interfaces:**
- Consumes: `LearningSession` and versioned events from Task 1.
- Produces: `LearningSessionRepository.create(session)`, `get(session_id)`, and `save(session, expected_version, event_id)`; `VersionConflict` and `SessionNotFound`.

- [ ] **Step 1: Write failing repository tests**

  Cover round-trip persistence, `save` incrementing the version exactly once, stale-version rejection, and replaying the same `event_id` without a second mutation.

- [ ] **Step 2: Run repository tests and verify failure**

  Run: `pytest tests/adapters/test_sqlite_repo.py -v`  
  Expected: FAIL because repository modules do not exist.

- [ ] **Step 3: Implement the repository protocol and SQLite adapter**

  Store each `LearningSession` as validated JSON with an integer version. Perform `expected_version` comparison and update in one SQLite transaction. Store processed event IDs and their serialized `LoopResult` so retrying a request is idempotent.

- [ ] **Step 4: Run repository tests**

  Run: `pytest tests/adapters/test_sqlite_repo.py -v`  
  Expected: PASS, including stale-write and duplicate-event cases.

- [ ] **Step 5: Commit persistence**

  Run: `git add src/chapterflow/ports/repository.py src/chapterflow/adapters/sqlite_repo.py tests/adapters/test_sqlite_repo.py && git commit -m "feat: persist versioned learning sessions"`

### Task 3: Tool Interfaces and Structured-Output Guards

**Files:**
- Create: `src/chapterflow/ports/tools.py`
- Create: `src/chapterflow/adapters/scripted_tools.py`
- Create: `tests/adapters/test_scripted_tools.py`

**Interfaces:**
- Consumes: Task 1 domain contracts.
- Produces: async protocols `GoalMapTool.draft/refine`, `DiagnosticTool.create`, `AssessmentTool.evaluate_diagnostic/evaluate_chapter`, `DecisionTool.choose`, `ResearchTool.find_sources`, and `ChapterTool.generate`; deterministic scripted implementations for tests.

- [ ] **Step 1: Write failing tool-contract tests**

  Assert each scripted tool returns the exact Pydantic result type, rejects an unknown next-action value, rejects a chapter with an unknown block type, and exposes a call log that proves tool ordering.

- [ ] **Step 2: Run tool tests and verify failure**

  Run: `pytest tests/adapters/test_scripted_tools.py -v`  
  Expected: FAIL because tool ports do not exist.

- [ ] **Step 3: Define the tool protocols**

  Each method accepts an immutable state snapshot plus the smallest task-specific input. It returns a proposal and never receives repository access. Define `ToolOutputError` for schema-invalid or invariant-breaking results.

- [ ] **Step 4: Implement scripted tools**

  Script outputs by scenario key so end-to-end tests can force `ADVANCE`, `REEXPLAIN`, `BACKFILL_PREREQUISITE`, and `SYNTHESIZE` without a live model or network.

- [ ] **Step 5: Run tool tests**

  Run: `pytest tests/adapters/test_scripted_tools.py -v`  
  Expected: PASS.

- [ ] **Step 6: Commit tool boundaries**

  Run: `git add src/chapterflow/ports/tools.py src/chapterflow/adapters/scripted_tools.py tests/adapters/test_scripted_tools.py && git commit -m "feat: define learning agent tool boundaries"`

### Task 4: Transition and Completion Policies

**Files:**
- Create: `src/chapterflow/domain/policies.py`
- Create: `tests/domain/test_policies.py`

**Interfaces:**
- Consumes: `LearningSession`, tool proposals, and events from Tasks 1 and 3.
- Produces: `assert_event_allowed(stage, event)`, `apply_evaluation(session, evaluation)`, `validate_decision(session, decision)`, and `completion_status(session)`.

- [ ] **Step 1: Write failing policy tests**

  Cover wrong-stage rejection; content state changing without mastery; verified mastery requiring accepted transfer, explanation, or synthesis evidence; final completion requiring all core nodes covered and mastered plus a passed final synthesis; and low-confidence open-answer evidence remaining non-verified.

- [ ] **Step 2: Run policy tests and verify failure**

  Run: `pytest tests/domain/test_policies.py -v`  
  Expected: FAIL because policies do not exist.

- [ ] **Step 3: Implement deterministic policies**

  `completion_status` returns `CONTINUE`, `READY_FOR_FINAL_SYNTHESIS`, `COMPLETE`, or `NEEDS_REVIEW`. A model may recommend completion, but only this function can set `LoopStage.COMPLETED`.

- [ ] **Step 4: Run policy tests**

  Run: `pytest tests/domain/test_policies.py -v`  
  Expected: PASS.

- [ ] **Step 5: Commit policies**

  Run: `git add src/chapterflow/domain/policies.py tests/domain/test_policies.py && git commit -m "feat: enforce learning loop policies"`

### Task 5: Session Start and Diagnostic Loop

**Files:**
- Create: `src/chapterflow/application/learning_loop.py`
- Create: `tests/application/test_learning_loop.py`

**Interfaces:**
- Consumes: repository, tool protocols, domain models, and policies from Tasks 1–4.
- Produces: `LearningLoop.start(command: StartLearning) -> LoopResult` and `LearningLoop.submit_diagnostic(command: SubmitDiagnostic) -> LoopResult`.

- [ ] **Step 1: Write failing start-loop tests**

  Assert `start` calls `GoalMapTool.draft` before `DiagnosticTool.create`, persists one session, and stops at `AWAITING_DIAGNOSTIC` with no chapter generated.

- [ ] **Step 2: Write failing diagnostic-submission tests**

  Assert the loop evaluates answers, refines the goal map, updates mastery, chooses one allowed next action, gathers sources, generates exactly one chapter, and stops at `AWAITING_CHAPTER_SUBMISSION`. Add a low-confidence answer case that cannot mark a core node verified.

- [ ] **Step 3: Run focused loop tests and verify failure**

  Run: `pytest tests/application/test_learning_loop.py -k "start or diagnostic" -v`  
  Expected: FAIL because `LearningLoop` does not exist.

- [ ] **Step 4: Implement `start`**

  Draft an initial goal-map skeleton, create a goal-specific diagnostic, persist once, and return the diagnostic client view. Any tool failure sets no new saved session unless a valid initial state can be represented as `NEEDS_REVIEW`.

- [ ] **Step 5: Implement `submit_diagnostic`**

  Validate stage and version, evaluate explicit evidence, refine state, validate a decision, retrieve sources, validate one generated chapter, then save atomically with the event ID.

- [ ] **Step 6: Run focused loop tests**

  Run: `pytest tests/application/test_learning_loop.py -k "start or diagnostic" -v`  
  Expected: PASS.

- [ ] **Step 7: Commit intake and diagnostic flow**

  Run: `git add src/chapterflow/application/learning_loop.py tests/application/test_learning_loop.py && git commit -m "feat: add goal-aware diagnostic loop"`

### Task 6: Chapter Submission and Adaptive Next Chapter

**Files:**
- Modify: `src/chapterflow/application/learning_loop.py`
- Modify: `tests/application/test_learning_loop.py`

**Interfaces:**
- Consumes: the `LearningLoop` and all prior task interfaces.
- Produces: `LearningLoop.submit_chapter(command: SubmitChapter) -> LoopResult`.

- [ ] **Step 1: Write failing adaptation tests**

  For the same topic and current chapter, script four evidence patterns: correct with high confidence, wrong after hints, explicit “too easy,” and a discovered prerequisite gap. Assert the next result respectively advances, re-explains or practices, skips verified material, and backfills a prerequisite. Assert the decision reason names the evidence and the newly generated chapter differs in target or structure, not only wording.

- [ ] **Step 2: Write failing invalid-output and media-degradation tests**

  Assert invalid chapter structure moves the loop to `NEEDS_REVIEW` without replacing the last valid chapter. Assert a missing image asset keeps the prose and interactions usable with alt text.

- [ ] **Step 3: Run chapter-loop tests and verify failure**

  Run: `pytest tests/application/test_learning_loop.py -k "chapter or adaptation" -v`  
  Expected: FAIL because `submit_chapter` does not exist.

- [ ] **Step 4: Implement `submit_chapter`**

  Validate the event, evaluate evidence, apply guarded goal/mastery updates, run completion policy, and either complete or call decision → research → chapter tools exactly once. Persist only after the entire proposed transition validates.

- [ ] **Step 5: Run chapter-loop tests**

  Run: `pytest tests/application/test_learning_loop.py -k "chapter or adaptation" -v`  
  Expected: PASS.

- [ ] **Step 6: Commit adaptive chapter flow**

  Run: `git add src/chapterflow/application/learning_loop.py tests/application/test_learning_loop.py && git commit -m "feat: adapt chapters from explicit learning evidence"`

### Task 7: End-to-End Completion and Replay Safety

**Files:**
- Modify: `tests/application/test_learning_loop.py`
- Modify: `src/chapterflow/application/learning_loop.py`
- Modify: `src/chapterflow/domain/policies.py`

**Interfaces:**
- Consumes: complete core loop from Tasks 1–6.
- Produces: verified terminal behavior and replay-safe event processing.

- [ ] **Step 1: Write failing end-to-end tests**

  Run one scripted session from intake through diagnostic, two adapted chapters, final synthesis, and `COMPLETED`. Add cases proving uncovered core content, unverified mastery, a failed synthesis, and a low-confidence assessment each prevent completion.

- [ ] **Step 2: Write failing replay and wrong-stage tests**

  Submit the same chapter event twice and assert the second response has `replayed=True`, the version is unchanged, and evidence count does not increase. Submit a chapter event while awaiting diagnostic and assert no state change.

- [ ] **Step 3: Run end-to-end tests and verify failure**

  Run: `pytest tests/application/test_learning_loop.py -k "complete or replay or wrong_stage" -v`  
  Expected: FAIL until terminal and replay behavior is wired through.

- [ ] **Step 4: Complete terminal and replay behavior**

  Generate a completion summary only after deterministic completion passes. Return stored results for processed event IDs before invoking any tool.

- [ ] **Step 5: Run all core tests**

  Run: `pytest tests/domain tests/adapters tests/application -v`  
  Expected: PASS.

- [ ] **Step 6: Commit the completed core loop**

  Run: `git add src/chapterflow tests && git commit -m "feat: complete replay-safe adaptive learning loop"`

### Task 8: Minimal HTTP Boundary

**Files:**
- Create: `src/chapterflow/api/app.py`
- Create: `tests/api/test_api.py`

**Interfaces:**
- Consumes: `LearningLoop` and event contracts.
- Produces: `POST /sessions`, `POST /sessions/{id}/diagnostic-submissions`, `POST /sessions/{id}/chapter-submissions`, and `GET /sessions/{id}`.

- [ ] **Step 1: Write failing API contract tests**

  Assert create returns `201` and a diagnostic view; submissions require `event_id` and `expected_version`; stale versions return `409`; wrong-stage events return `422`; duplicate event IDs return `200` with `replayed=true`; and `GET` returns a progress-safe view rather than internal tool prompts.

- [ ] **Step 2: Run API tests and verify failure**

  Run: `pytest tests/api/test_api.py -v`  
  Expected: FAIL because the API does not exist.

- [ ] **Step 3: Implement the FastAPI boundary**

  Map HTTP requests to domain events and map `SessionNotFound`, `VersionConflict`, transition errors, and `NEEDS_REVIEW` to explicit responses. Do not duplicate loop logic in route handlers.

- [ ] **Step 4: Run API and full test suite**

  Run: `pytest -v`  
  Expected: PASS.

- [ ] **Step 5: Run lint and type checks**

  Run: `ruff check .`  
  Expected: no violations.

- [ ] **Step 6: Commit the HTTP boundary**

  Run: `git add src/chapterflow/api/app.py tests/api/test_api.py pyproject.toml && git commit -m "feat: expose adaptive learning loop API"`

## Deferred Follow-Up Plans

After this plan passes its end-to-end tests, create separate plans for:

1. a browser reading experience for structured chapter blocks;
2. a real model adapter, prompt/version management, and source retrieval;
3. image search/generation and asset storage;
4. production authentication, privacy, observability, and deployment.

These do not block validating whether the learning loop itself adapts correctly.
