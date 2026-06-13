"""Mart test harness — an eval harness for commerce.

Answers the question that is otherwise untestable: "when a user needs an item,
does Mart return the right one?" Takes a structured product spec, runs it through
Mart's real search engine (services.mart.search_service.SearchService), and grades
the output on five axes (retrieval, constraint, taste, junk, link).

Split into a pure-Python core (this package) and a thin MCP wrapper (mart_mcp/),
mirroring the eura_mcp profile-injection pattern. The core is import-clean and
pytest-testable without MCP or a live network; the MCP surface just calls it.

See EURA_MART_TEST_HARNESS_SPEC.md (repo root) for the product description.
"""

from __future__ import annotations

from services.mart.harness.specs import ProductSpec, get_spec_set, list_spec_sets

__all__ = ["ProductSpec", "get_spec_set", "list_spec_sets"]
