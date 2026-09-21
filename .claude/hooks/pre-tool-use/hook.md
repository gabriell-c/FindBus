# Pre-ToolUse Hook - Quality Gate for FindBus

## Purpose
Prevent destructive or incomplete actions without quality verification.

## Trigger
Runs before specific tool calls (Git commits, runs, edits).

## Check Rules

### Before `git commit`
1. Run core tests: `python -m pytest tests/test_graph.py tests/test_cache.py -q`
2. If tests fail → BLOCK the commit
3. If tests pass → Allow commit

### Before `git push`
1. Run full test suite: `python -m pytest tests/ -q --tb=short`
2. Check for uncommitted test failures
3. If failing → BLOCK the push

### Before `rm -rf` or `rm -r`
1. Verify the path is NOT in `src/` or `data/`
2. If trying to delete core files → BLOCK and warn

## What to Report
- ✅ Pre-check passed → proceeding
- ❌ Pre-check failed → BLOCKING action
- ⚠️ Warning → proceeding with caution

## Safety First
Always prefer blocking unsafe actions over allowing them.
