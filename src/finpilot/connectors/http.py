"""Resilient HTTP client shared by every connector.

Failures are sorted into three kinds because the workflow engine treats them differently:
transient errors are retried later, conflicts carry business meaning, and permanent errors
stop the run and wait for a person.
"""

import threading
import time
from typing import Any

import httpx

from finpilot.telemetry import CONNECTOR_CALLS, log


class ConnectorError(Exception):
    """Base class for anything a connector raises."""


class TransientError(ConnectorError):
    """Timeouts, 429 and 5xx. Safe to retry: writes carry an idempotency key."""


class ConflictError(ConnectorError):
    """409: the target system refused because of its own state, such as a duplicate bill."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class PermanentError(ConnectorError):
    """Any other 4xx. Retrying will not help."""


class CircuitBreaker:
    """Stops calling a system that keeps failing, then lets one probe through."""

    def __init__(self, threshold: int = 5, cooldown: float = 15.0) -> None:
        self.threshold, self.cooldown = threshold, cooldown
        self._failures = 0
        self._opened_at = 0.0
        self._lock = threading.Lock()

    def before_call(self) -> None:
        with self._lock:
            if self._failures < self.threshold:
                return
            if time.monotonic() - self._opened_at < self.cooldown:
                raise TransientError("circuit open: the system is failing, not calling it")
            self._opened_at = time.monotonic()  # this caller is the probe; others keep waiting

    def after_call(self, ok: bool) -> None:
        with self._lock:
            if ok:
                self._failures = 0
                return
            self._failures += 1
            if self._failures == self.threshold:
                self._opened_at = time.monotonic()


class HttpSystem:
    def __init__(self, name: str, base_url: str, api_key: str, timeout: float = 5.0) -> None:
        self.name = name
        self.breaker = CircuitBreaker()
        self._client = httpx.Client(
            base_url=base_url, headers={"X-Api-Key": api_key}, timeout=timeout, trust_env=False
        )

    def get(self, path: str, **params: Any) -> Any:
        """GET with two quick retries. Longer waits are left to the workflow engine."""
        for attempt in range(3):
            try:
                return self._send("GET", path, params=params)
            except TransientError:
                if attempt == 2:
                    raise
                time.sleep(0.05 * 2**attempt)
        raise AssertionError("unreachable")

    def post(self, path: str, body: Any, idempotency_key: str) -> Any:
        return self._send("POST", path, json=body, headers={"Idempotency-Key": idempotency_key})

    def _send(self, method: str, path: str, **kwargs: Any) -> Any:
        self.breaker.before_call()
        outcome = "error"
        try:
            response = self._client.request(method, path, **kwargs)
            code = response.status_code
            if code == 429 or code >= 500:
                raise TransientError(f"{self.name} returned {code} for {method} {path}")
            self.breaker.after_call(ok=True)
            if code == 409:
                outcome = "conflict"
                detail = response.json()["detail"]
                raise ConflictError(detail["code"], detail["message"])
            if code >= 400:
                outcome = "rejected"
                raise PermanentError(f"{self.name} returned {code} for {method} {path}")
            outcome = "ok"
            return response.json()
        except (httpx.TransportError, TransientError) as exc:
            self.breaker.after_call(ok=False)
            log("connector", "call failed", system=self.name, path=path, error=str(exc))
            if isinstance(exc, TransientError):
                raise
            raise TransientError(f"{self.name} unreachable: {type(exc).__name__}") from exc
        finally:
            CONNECTOR_CALLS.labels(self.name, outcome).inc()

    def close(self) -> None:
        self._client.close()
