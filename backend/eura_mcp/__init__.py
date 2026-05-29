"""Eura Profile Injection MCP.

A local stdio MCP server that seeds synthetic `test_`-prefixed user profiles into
Eura's real database, drives them through the real `MiraController`, and returns
the coaching response plus diagnostics. See EURA_MCP_IMPLEMENTATION_PLAN.md.

Package is named `eura_mcp` (not `mcp`) to avoid shadowing the installed `mcp`
library, since the backend runs with `backend/` on sys.path.
"""
