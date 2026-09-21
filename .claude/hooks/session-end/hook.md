# Session End Hook - Quality Gate for FindBus

## Purpose
Before Claude marks a task as "done", run a quality gate to ensure the project remains functional.

## Trigger
This hook runs automatically when the session ends.

## What to Check

### 1. Core Tests (Required)
```bash
python -m pytest tests/test_graph.py tests/test_cache.py tests/test_scraper_cache_integration.py -v --tb=short
```

### 2. Linting Check (Recommended)
```bash
python -m ruff check src/ tests/
```

### 3. Quick Import Test
```bash
python -c "import src.core.graph; import src.core.distance; import src.cache.sqlite_cache; print('✅ All core modules import successfully')"
```

## Pass Criteria
- All core tests MUST pass
- No linting errors in new/modified files
- Core modules must import without errors

## What to Report
At the end of the session, output a summary:
- ✅ Tests passed / ❌ Tests failed
- ⚠️ Linting issues (if any)
- 📦 Import status

## Actions on Failure
If tests fail:
1. Do NOT mark the task as complete
2. Show the failing test output
3. Offer to fix the issues
4. Re-run tests after fixes

If linting has issues:
1. Show the linting errors
2. Offer to auto-fix with `ruff check --fix`
3. Do not block task completion unless errors are critical
