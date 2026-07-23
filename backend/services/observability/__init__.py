"""Observability — carriers for per-turn diagnostic records.

Nothing in here may ever affect behaviour or add latency to a turn. Every entry
point is defensive: it swallows its own exceptions and degrades to "no record".
"""
