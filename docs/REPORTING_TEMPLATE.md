# Daily Engineering Progress Report Template

Save each daily report as `docs/progress/DAY-XX-REPORT.md` (zero-padded `01` through `30`).
Status tags must strictly use: `COMPLETED`, `PARTIALLY COMPLETED`, `INCOMPLETE`, or `BLOCKED`.
Never fabricate command outputs, test counts, or commit/push status.

---

```markdown
# DAY-XX REPORT — <Day Title>

- **Date:** YYYY-MM-DD
- **Phase:** Phase <N> — <Phase Name>
- **Day:** Day <XX> of 30
- **Overall Day Status:** COMPLETED | PARTIALLY COMPLETED | INCOMPLETE | BLOCKED

## 1. Day and Phase
<Phase, day number, and milestone context.>

## 2. Objectives
- <Objective 1>
- <Objective 2>

## 3. Completed Tasks
- [x] <Task completed and verified>

## 4. Detailed Implementation Summary
<Concise technical summary of modules, endpoints, schemas, or UI components built.>

## 5. Files Created
- `<relative/path>`

## 6. Files Modified
- `<relative/path>`

## 7. Files Deleted
- None (or list deleted paths)

## 8. Architecture Decisions
- <Reference ADR-XXX in `docs/DECISIONS.md` or note "None">

## 9. Dependencies Added or Removed
- Added: <package@version or "None">
- Removed: <package or "None">

## 10. Commands Executed
- `<exact command>` — <outcome>

## 11. Tests Executed
- `<test suite / command>`

## 12. Actual Pass/Fail Results
- <Exact counts observed: X passed, Y failed, Z skipped — or "Not run (reason)">

## 13. Security Checks
- <RBAC, machine isolation, secrets scan, input validation, or prompt-injection checks performed>

## 14. Bugs and Resolutions
- <Issue observed and how it was resolved, or "None">

## 15. Known Limitations
- <Honest limitations or unimplemented capabilities>

## 16. Incomplete Work
- <Any unfinished tasks with status `INCOMPLETE` / `PARTIALLY COMPLETED` / `BLOCKED`, or "None">

## 17. Git Commit Hash
- `<full 40-char SHA>` (`<commit message>`)

## 18. Git Push Verification
- `<Verified push to origin/main / Not pushed (reason)>`

## 19. Final Repository State
- Branch: `main`
- Working tree: clean / dirty (<details>)

## 20. Next Day's Recommended Actions
- <Exact first step for Day XX+1>
```
