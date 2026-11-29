# ACTIVE OWNER DIRECTIVE — 2026-11-29: one task at a time. Implement a single task, run every test covering it (own tests, touched-module DB tests, no-DB suite, frontend tsc/eslint/build, targeted persona cells), fix until green, commit+push, mark TASKS.md, then the next task. The 2026-11-25 milestone-batched gate protocol is superseded.

# OWNER DIRECTIVE — 2026-11-10

Claude owns the entire remaining FMCG ERP backlog. Read `coordination/CLAUDE_AUTONOMOUS_EXECUTION_POLICY.md`, root `TASKS.md`, and `AGENTS.md` before implementation. The legacy H!veAI .hiveai adapter instructions below are superseded; do not create/read/update .hiveai state. Do not wait for ChatGPT approval or task-by-task prompts. Test each task fully on its own before the next (2026-11-29 directive). Preserve owner changes, work only on existing main checkout, and update TASKS.md honestly.

---

# H!veAI mandatory control-plane adapter (HISTORICAL — superseded 2026-11-10/2026-11-25; do not read/write .hiveai; root TASKS.md is the only tracker)

Before doing project work, read `.hiveai/RULES.md`, `.hiveai/PROJECT.json`, and the v3 machine block in `.hiveai/TASKS.md`. The tracked GitHub branch is current-state authority; local folders are execution workspaces.

After every meaningful task/workflow/audit/session state change, update the v3 TASKS block and append-only EVENTS.jsonl, then commit and push the tracked branch before claiming completion.

Do not create a competing task ledger. Provider-specific behavior must not change H!veAI state semantics.


---


# CLAUDE.md

Behavioral guidelines to reduce common LLM coding mistakes. Merge with project-specific instructions as needed.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
\`\`\`
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
\`\`\`

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.

## H!veAI GitHub tracking

- The repository root TASKS.md is the only current project-status tracker.
- Keep the Project Status fields and task rows current when work changes state.
- Commit and push TASKS.md with the implementation evidence that it describes.
- Do not create or revive .hiveai PROJECT/RULES/TASKS/STATE/HANDOFF/EVENTS files as a competing tracker.
