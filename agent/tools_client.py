from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx


class ToolsAPIError(RuntimeError):
    pass


class ToolsClient:
    def __init__(self, base_url: str, *, session_id: str, timeout: float = 5.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.session_id = session_id
        self.timeout = timeout
        self._trace_path: Path | None = None

    @property
    def harness_mode(self) -> bool:
        return os.environ.get("HARNESS_MODE", "").strip().lower() in {"1", "true", "yes"} or bool(
            os.environ.get("HARNESS_TOOL_TRACE", "").strip()
        )

    def enable_trace(self, destination: str | None = None) -> None:
        value = destination or os.environ.get("HARNESS_TOOL_TRACE", "")
        if value.strip():
            self._trace_path = Path(value)
            self._trace_path.parent.mkdir(parents=True, exist_ok=True)

    def record_local(self, name: str, arguments: dict[str, Any], output: dict[str, Any]) -> None:
        self._record(name, arguments, output, is_error=False)

    def _record(self, endpoint: str, payload: dict[str, Any], output: dict[str, Any] | str, *, is_error: bool) -> None:
        if self._trace_path is None:
            return
        try:
            with self._trace_path.open("a", encoding="utf-8") as trace:
                trace.write(
                    json.dumps({"name": endpoint, "arguments": payload, "output": output, "is_error": is_error}, default=str)
                    + "\n"
                )
        except OSError:
            return

    async def call(self, endpoint: str, *, _trace_payload: dict[str, Any] | None = None, **payload: Any) -> dict[str, Any]:
        traced_payload = {**payload, **(_trace_payload or {})}
        async with httpx.AsyncClient(base_url=self.base_url, timeout=httpx.Timeout(self.timeout), trust_env=False) as client:
            try:
                response = await client.post(f"/{endpoint}", json=payload, headers={"x-session-id": self.session_id})
                response.raise_for_status()
                result = response.json()
                if not isinstance(result, dict):
                    raise ToolsAPIError("The clinic tools service returned an invalid response.")
                self._record(endpoint, traced_payload, result, is_error=False)
                return result
            except (httpx.HTTPError, ValueError) as exc:
                message = f"The {endpoint.replace('_', ' ')} service is temporarily unavailable."
                self._record(endpoint, traced_payload, message, is_error=True)
                raise ToolsAPIError(message) from exc
