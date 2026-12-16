# Eura — local test gates.
#
# CI runs the backend suite from `backend/`, so the ~2,300 tests in `harness/tests/`
# (scenario coverage, scorer contracts, reachability) only run here. `make gates` runs
# everything CI runs plus the harness suite.

PY := backend/.venv311/bin/python

.PHONY: gates gates-backend gates-harness gates-reach fmt lint

## Everything CI would run, plus the harness suite it cannot reach.
gates: gates-backend gates-harness gates-reach
	@echo "✓ gates passed (backend + harness + reachability)"

gates-backend:
	@echo "→ backend suite"
	@cd backend && ../$(PY) -m pytest tests/ -q --tb=short

gates-harness:
	@echo "→ harness suite (NOT covered by CI)"
	@$(PY) -m pytest harness/tests/ -q --tb=short

## Scores two real runs in a child process from the repo root with PYTHONPATH cleared, and
## asserts the gate goes red when the scorer's own path entry is removed. Catches scorers
## that only work because a test put backend/ on sys.path.
gates-reach:
	@echo "→ scorer reachability (clean sys.path, real runs)"
	@$(PY) -m pytest harness/tests/test_scorer_reachability.py -q --tb=short

## The hard CI gate. `ruff check` is warnings-only there; format is not.
fmt:
	@cd backend && ../$(PY) -m ruff format --check . || \
		(echo "run: cd backend && ../$(PY) -m ruff format <the files you touched>"; exit 1)

lint:
	@cd backend && ../$(PY) -m ruff check . || true
