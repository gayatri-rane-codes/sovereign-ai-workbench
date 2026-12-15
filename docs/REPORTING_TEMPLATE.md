# Daily Engineering Progress Report Template

Save each daily report as `docs/progress/DAY-XX-REPORT.md` (zero-padded `01` through `30`).
Status tags must strictly use: `COMPLETED`, `PARTIALLY COMPLETED`, `INCOMPLETE`, or `BLOCKED`.
Never fabricate command outputs, test counts, or commit/push status.

This reconciled template preserves every section from the original 20-section template AND every item from the 21-item daily reporting specification (ADR-006).

---

```markdown
# DAY-XX REPORT — <Day Title>

- **Date:** YYYY-MM-DD
- **Phase:** Phase <N> — <Phase Name>
- **Day:** Day <XX> of 30
- **Overall Day Status:** COMPLETED | PARTIALLY COMPLETED | INCOMPLETE | BLOCKED

## 1. Phase and Day
<Phase, day number, and milestone context.>

## 2. Objectives
- <Objective 1>
- <Objective 2>

## 3. Tasks Attempted
- <Task 1 attempted during the day>

## 4. Tasks Completed
- [x] <Task completed and verified>

## 5. Tasks Incomplete
- [ ] <Any unfinished task with reason, or "None">

## 6. Detailed Implementation Summary
<Concise technical summary of modules, endpoints, schemas, or UI components built.>

## 7. Files Created
- `<relative/path>` (or "None")

## 8. Files Modified
- `<relative/path>` (or "None")

## 9. Files Deleted
- None (or list deleted paths)

## 10. Architecture Decisions
- <Reference ADR-XXX in `docs/DECISIONS.md` or note "None">

## 11. Dependencies Added or Removed
- Added: <package@version or "None">
- Removed: <package or "None">

## 12. Commands Executed
- `<exact command>` — <outcome>

## 13. Tests Performed
- `<test suite / command>`

## 14. Test Results (Actual Pass/Fail)
- <Exact counts observed: X passed, Y failed, Z skipped — or "Not run (reason)">

## 15. Security Verification
- <RBAC, machine isolation, secrets scan, input validation, or prompt-injection checks performed>

## 16. Bugs Discovered
- <Bug observed during implementation or testing, or "None">

## 17. Bugs Fixed
- <Resolution applied and verified for each discovered bug, or "None">

## 18. Known Limitations
- <Honest limitations or unimplemented capabilities>

## 19. Outstanding Blockers
- <Unresolved external/environment/dependency blockers, or "None">

## 20. Git Commit Hash
- `<full 40-char SHA>` (`<commit message>`)

## 21. Git Push Verification
- `<Verified push to origin/main / Not pushed (reason)>`

## 22. Final Repository State
- Branch: `main`
- Working tree: clean / dirty (<details>)

## 23. Remaining Tasks
- <Pending tasks carrying forward from `NEXT_ACTIONS.md` or within the current phase>

## 24. Exact Next-Day Starting Point
- <Exact first step for Day XX+1>
```
