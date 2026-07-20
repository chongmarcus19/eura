"""Regression guard for the Pinterest FashionCLIP pre-filter wiring.

The pre-filter was a silent no-op in prod for months: `sync.py` imported
`AsyncFashionCLIP` from `services.fashionclip.async_fashionclip` (a module that
does not exist) and called `load_model()` (a method that does not exist). Both
mistakes were swallowed by a broad `try/except`, so `fashionclip` fell to None
and every pin reached GPT-4V unfiltered — with no test to catch it.

These tests pin the wiring and the method contract that `sync.py` depends on,
so a future rename fails loudly in CI instead of silently disabling the filter.
They are intentionally lightweight — importing the module does NOT load the
model (that happens lazily on first `get_async_fashionclip()` call).
"""

import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest


def test_prefilter_import_resolves():
    """The exact symbol sync.py imports must exist and be an async factory."""
    from services.computer_vision import get_async_fashionclip

    assert inspect.iscoroutinefunction(get_async_fashionclip), (
        "get_async_fashionclip must be awaitable — sync.py does `fashionclip = await get_async_fashionclip()`"
    )


@pytest.mark.parametrize("method", ["initialize", "get_image_embedding", "text_image_similarity"])
def test_async_fashionclip_exposes_methods_sync_relies_on(method):
    """Pin the async methods sync.py's pre-filter calls.

    Catches the original bug directly: the load method is `initialize()`, not
    `load_model()`; the filter calls `get_image_embedding()` and
    `text_image_similarity()`. A rename here would re-break the pre-filter.
    """
    from services.computer_vision import AsyncFashionCLIP

    fn = getattr(AsyncFashionCLIP, method, None)
    assert fn is not None, f"AsyncFashionCLIP is missing {method}() — sync.py's pre-filter calls it"
    assert inspect.iscoroutinefunction(fn), f"{method}() must be async"


def test_sync_does_not_reference_the_dead_module():
    """sync.py must not regress to the non-existent import that caused the no-op."""
    import services.pinterest.sync as sync_mod

    src = inspect.getsource(sync_mod)
    assert "services.fashionclip.async_fashionclip" not in src, (
        "sync.py imports the dead module again — the pre-filter would silently no-op"
    )
    assert "load_model(" not in src, "sync.py calls load_model() — that method does not exist"
    assert "get_async_fashionclip" in src, "sync.py no longer wires up the FashionCLIP pre-filter"
