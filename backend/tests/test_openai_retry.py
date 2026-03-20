"""
Unit tests for OpenAI client retry wrapper (_call_with_retry).
Verifies exponential backoff on transient errors and pass-through on success.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, AsyncMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from openai import RateLimitError, APITimeoutError, APIConnectionError, InternalServerError
from services.llm.openai_client import (
    OpenAIClient, async_call_with_retry, _MAX_RETRIES, _BACKOFF_BASE,
    _openai_breaker, CircuitBreaker, CircuitOpenError,
)


@pytest.fixture(autouse=True)
def reset_circuit_breaker():
    """Reset the global circuit breaker before each test to prevent state bleed."""
    _openai_breaker.record_success()
    yield
    _openai_breaker.record_success()


@pytest.fixture
def client():
    """Create an OpenAIClient with a mocked underlying OpenAI SDK client."""
    with patch("services.llm.openai_client.OpenAI"):
        c = OpenAIClient(api_key="test-key")
        c.client = MagicMock()
        return c


class TestCallWithRetry:

    def test_success_on_first_attempt(self, client):
        """No retries needed when the call succeeds immediately."""
        expected = MagicMock()
        client.client.chat.completions.create.return_value = expected

        result = client._call_with_retry(model="gpt-4o", messages=[])
        assert result is expected
        assert client.client.chat.completions.create.call_count == 1

    def test_retries_on_rate_limit_then_succeeds(self, client):
        """Should retry on 429 and succeed on the second attempt."""
        expected = MagicMock()
        error = RateLimitError(
            message="Rate limit exceeded",
            response=MagicMock(status_code=429, headers={}),
            body=None,
        )
        client.client.chat.completions.create.side_effect = [error, expected]

        with patch("services.llm.openai_client.time.sleep") as mock_sleep:
            result = client._call_with_retry(model="gpt-4o", messages=[])

        assert result is expected
        assert client.client.chat.completions.create.call_count == 2
        mock_sleep.assert_called_once_with(_BACKOFF_BASE)

    def test_retries_on_server_error_then_succeeds(self, client):
        """Should retry on 500 and succeed on the third attempt."""
        expected = MagicMock()
        error = InternalServerError(
            message="Internal server error",
            response=MagicMock(status_code=500, headers={}),
            body=None,
        )
        client.client.chat.completions.create.side_effect = [error, error, expected]

        with patch("services.llm.openai_client.time.sleep") as mock_sleep:
            result = client._call_with_retry(model="gpt-4o", messages=[])

        assert result is expected
        assert client.client.chat.completions.create.call_count == 3
        # Backoff: 1s, 2s
        assert mock_sleep.call_count == 2
        mock_sleep.assert_any_call(1.0)
        mock_sleep.assert_any_call(2.0)

    def test_raises_after_max_retries(self, client):
        """Should raise the last exception after exhausting all retries."""
        error = APITimeoutError(request=MagicMock())
        client.client.chat.completions.create.side_effect = error

        with patch("services.llm.openai_client.time.sleep"):
            with pytest.raises(APITimeoutError):
                client._call_with_retry(model="gpt-4o", messages=[])

        assert client.client.chat.completions.create.call_count == _MAX_RETRIES

    def test_non_transient_error_not_retried(self, client):
        """Non-transient errors (e.g. BadRequestError) should propagate immediately."""
        from openai import BadRequestError
        error = BadRequestError(
            message="Invalid request",
            response=MagicMock(status_code=400, headers={}),
            body=None,
        )
        client.client.chat.completions.create.side_effect = error

        with pytest.raises(BadRequestError):
            client._call_with_retry(model="gpt-4o", messages=[])

        assert client.client.chat.completions.create.call_count == 1

    def test_connection_error_retried(self, client):
        """APIConnectionError (network issues) should be retried."""
        expected = MagicMock()
        error = APIConnectionError(request=MagicMock())
        client.client.chat.completions.create.side_effect = [error, expected]

        with patch("services.llm.openai_client.time.sleep"):
            result = client._call_with_retry(model="gpt-4o", messages=[])

        assert result is expected
        assert client.client.chat.completions.create.call_count == 2


class TestAsyncCallWithRetry:
    """Tests for the async_call_with_retry module-level function."""

    @pytest.mark.asyncio
    async def test_success_on_first_attempt(self):
        mock_client = MagicMock()
        expected = MagicMock()
        mock_client.chat.completions.create = AsyncMock(return_value=expected)

        result = await async_call_with_retry(mock_client, model="gpt-4o", messages=[])
        assert result is expected
        assert mock_client.chat.completions.create.call_count == 1

    @pytest.mark.asyncio
    async def test_retries_on_rate_limit_then_succeeds(self):
        mock_client = MagicMock()
        expected = MagicMock()
        error = RateLimitError(
            message="Rate limit exceeded",
            response=MagicMock(status_code=429, headers={}),
            body=None,
        )
        mock_client.chat.completions.create = AsyncMock(side_effect=[error, expected])

        with patch("services.llm.openai_client.asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            result = await async_call_with_retry(mock_client, model="gpt-4o", messages=[])

        assert result is expected
        assert mock_client.chat.completions.create.call_count == 2
        mock_sleep.assert_called_once_with(_BACKOFF_BASE)

    @pytest.mark.asyncio
    async def test_raises_after_max_retries(self):
        mock_client = MagicMock()
        error = APITimeoutError(request=MagicMock())
        mock_client.chat.completions.create = AsyncMock(side_effect=error)

        with patch("services.llm.openai_client.asyncio.sleep", new_callable=AsyncMock):
            with pytest.raises(APITimeoutError):
                await async_call_with_retry(mock_client, model="gpt-4o", messages=[])

        assert mock_client.chat.completions.create.call_count == _MAX_RETRIES

    @pytest.mark.asyncio
    async def test_non_transient_error_not_retried(self):
        from openai import BadRequestError
        mock_client = MagicMock()
        error = BadRequestError(
            message="Invalid request",
            response=MagicMock(status_code=400, headers={}),
            body=None,
        )
        mock_client.chat.completions.create = AsyncMock(side_effect=error)

        with pytest.raises(BadRequestError):
            await async_call_with_retry(mock_client, model="gpt-4o", messages=[])

        assert mock_client.chat.completions.create.call_count == 1


class TestCircuitBreaker:
    """Tests for the CircuitBreaker state machine."""

    def test_starts_closed(self):
        cb = CircuitBreaker(failure_threshold=3, recovery_timeout=30)
        assert cb.state == "closed"
        assert cb.can_execute() is True

    def test_stays_closed_below_threshold(self):
        cb = CircuitBreaker(failure_threshold=3, recovery_timeout=30)
        cb.record_failure()
        cb.record_failure()
        assert cb.state == "closed"
        assert cb.can_execute() is True

    def test_opens_at_threshold(self):
        cb = CircuitBreaker(failure_threshold=3, recovery_timeout=30)
        cb.record_failure()
        cb.record_failure()
        cb.record_failure()
        assert cb.state == "open"
        assert cb.can_execute() is False

    def test_success_resets_failure_count(self):
        cb = CircuitBreaker(failure_threshold=3, recovery_timeout=30)
        cb.record_failure()
        cb.record_failure()
        cb.record_success()
        assert cb.state == "closed"
        cb.record_failure()
        cb.record_failure()
        assert cb.state == "closed"

    def test_half_open_after_cooldown(self):
        cb = CircuitBreaker(failure_threshold=2, recovery_timeout=0.1)
        cb.record_failure()
        cb.record_failure()
        assert cb.state == "open"
        assert cb.can_execute() is False

        import time
        time.sleep(0.15)
        assert cb.can_execute() is True
        assert cb.state == "half-open"

    def test_half_open_closes_on_success(self):
        cb = CircuitBreaker(failure_threshold=2, recovery_timeout=0.1)
        cb.record_failure()
        cb.record_failure()

        import time
        time.sleep(0.15)
        cb.can_execute()  # transitions to half-open
        cb.record_success()
        assert cb.state == "closed"

    def test_half_open_reopens_on_failure(self):
        cb = CircuitBreaker(failure_threshold=2, recovery_timeout=0.1)
        cb.record_failure()
        cb.record_failure()

        import time
        time.sleep(0.15)
        cb.can_execute()  # transitions to half-open
        cb.record_failure()
        cb.record_failure()
        assert cb.state == "open"

    def test_half_open_allows_only_one_probe(self):
        """Only one concurrent probe should be allowed in half-open state."""
        cb = CircuitBreaker(failure_threshold=2, recovery_timeout=0.1)
        cb.record_failure()
        cb.record_failure()

        import time
        time.sleep(0.15)

        # First probe allowed
        assert cb.can_execute() is True
        assert cb.state == "half-open"

        # Second concurrent probe blocked while first is in flight
        assert cb.can_execute() is False

        # After first probe succeeds, circuit closes and new calls are allowed
        cb.record_success()
        assert cb.can_execute() is True
        assert cb.state == "closed"

    def test_sync_retry_raises_circuit_open(self, client):
        """When circuit is open, _call_with_retry raises CircuitOpenError immediately."""
        _openai_breaker._state = "open"
        _openai_breaker._last_failure = __import__("time").time()

        with pytest.raises(CircuitOpenError):
            client._call_with_retry(model="gpt-4o", messages=[])
        assert client.client.chat.completions.create.call_count == 0

    @pytest.mark.asyncio
    async def test_async_retry_raises_circuit_open(self):
        """When circuit is open, async_call_with_retry raises CircuitOpenError immediately."""
        _openai_breaker._state = "open"
        _openai_breaker._last_failure = __import__("time").time()

        mock_client = MagicMock()
        mock_client.chat.completions.create = AsyncMock()

        with pytest.raises(CircuitOpenError):
            await async_call_with_retry(mock_client, model="gpt-4o", messages=[])
        assert mock_client.chat.completions.create.call_count == 0

    def test_exhausted_retries_record_single_failure(self, client):
        """Exhausting all retries records exactly one breaker failure."""
        error = APITimeoutError(request=MagicMock())
        client.client.chat.completions.create.side_effect = error

        with patch("services.llm.openai_client.time.sleep"):
            with pytest.raises(APITimeoutError):
                client._call_with_retry(model="gpt-4o", messages=[])

        assert _openai_breaker._failures == 1
        assert _openai_breaker.state == "closed"
