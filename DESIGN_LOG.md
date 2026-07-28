# Design Log

Short, dated notes on decisions and non-obvious history that a future reader (or `git bisect`)
would otherwise have to reverse-engineer. Newest first.

---

## 2026-07-28 — PR #454 squash bundles the mcp pin AND Shopify Phase 1

`fix(ci): pin mcp<2` (#454, commit `53b9432`) also contains the **Shopify Phase 1 pool-hygiene**
diff (defects 4/5/7 — `services/shopify/{normalize,query,feed_hook}.py`, its tests, sysmodel regen),
which was meant to land as its own PR #453. A branch-management slip during the `mcp 2.0.0` CI
fire-fight bundled the two. #453 was closed as superseded.

**Bisectability warning:** reverting #454 to drop the `mcp<2` pin will ALSO revert Shopify pool
hygiene. To remove only the pin, cherry-pick out just the `backend/requirements-mcp.txt` change.
Not re-split after the fact (per CD) because the code is correct and main was green — re-splitting
risked more than the attribution was worth.

Follow-up: the `mcp<2` pin is a stopgap; the 2.x migration is tracked as its own issue (mcp.server.fastmcp
moved in 2.0 — eura_mcp / sandbox_mcp / mart_mcp / sysmodel_mcp import the old path).
