# Eura — local gates.
#
# WHY THIS EXISTS. `harness/tests/` is not run by CI. The backend-tests job pins
# `working-directory: backend` and runs `pytest tests/`, and `harness/` lives at the
# repo root, so ~468 tests gate nothing — including `test_scenario_coverage.py`,
# which enforces the pack contract, and every gate the 2026-08-24 truth-and-judgment
# round adds. The CI job itself is ruled flag-not-build (Wahab, board #2), so an
# invoked local target is the whole mitigation.
#
# `make gates` is named in every commit note that adds a detector. If you are adding
# one and have not run this, the gate you just wrote is protected by nothing.
#
# CI status as of 2026-08-24: ALIVE and green (~7min, 6 jobs). The earlier
# assumption that Actions billing had been dead since 2026-08-13 is not true.

PY := backend/.venv311/bin/python

.PHONY: gates gates-backend gates-harness fmt lint

## Everything CI would run, plus the harness suite it cannot reach.
gates: gates-backend gates-harness
	@echo "✓ gates passed (backend + harness)"

gates-backend:
	@echo "→ backend suite"
	@cd backend && ../$(PY) -m pytest tests/ -q --tb=short

gates-harness:
	@echo "→ harness suite (NOT covered by CI)"
	@$(PY) -m pytest harness/tests/ -q --tb=short

## The hard CI gate. `ruff check` is warnings-only there; format is not.
fmt:
	@cd backend && ../$(PY) -m ruff format --check . || \
		(echo "run: cd backend && ../$(PY) -m ruff format <the files you touched>"; exit 1)

lint:
	@cd backend && ../$(PY) -m ruff check . || true
