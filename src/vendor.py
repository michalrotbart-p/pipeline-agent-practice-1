"""HTTP client for the mock vendor API."""

import json
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class VendorError(RuntimeError):
    """The vendor request failed after the supported retries."""


class VendorBudgetError(VendorError):
    """The vendor has no remaining request budget."""


class VendorClient:
    def __init__(
        self, base_url: str = "http://127.0.0.1:8099", max_attempts: int = 5
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        self.base_url = base_url.rstrip("/")
        self.max_attempts = max_attempts

    def _request(self, method: str, path: str, payload: object | None = None) -> Any:
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"} if body else {}
        request = Request(f"{self.base_url}{path}", data=body, headers=headers, method=method)
        error = "vendor request failed"
        for attempt in range(self.max_attempts):
            try:
                with urlopen(request, timeout=30) as response:
                    return json.loads(response.read().decode("utf-8"))
            except HTTPError as exc:
                if exc.code == 402:
                    exc.close()
                    raise VendorBudgetError("vendor budget exhausted") from exc
                if exc.code == 429:
                    retry_after = exc.headers.get("Retry-After", "1")
                    try:
                        delay = max(0.0, float(retry_after))
                    except ValueError:
                        delay = 1.0
                    error = "vendor rate limit"
                elif exc.code >= 500:
                    delay = min(0.25 * (2**attempt), 5.0)
                    error = f"vendor returned HTTP {exc.code}"
                else:
                    exc.close()
                    raise VendorError(f"vendor returned HTTP {exc.code}") from exc
                exc.close()
            except URLError as exc:
                delay = min(0.25 * (2**attempt), 5.0)
                error = f"vendor connection failed: {exc.reason}"
            except json.JSONDecodeError as exc:
                raise VendorError("vendor returned invalid JSON") from exc

            if attempt + 1 < self.max_attempts:
                time.sleep(delay)

        raise VendorError(f"{error} after {self.max_attempts} attempts")

    def get_stats(self) -> dict[str, Any]:
        value = self._request("GET", "/stats")
        if not isinstance(value, dict):
            raise VendorError("vendor stats response must be an object")
        return value

    def classify(self, texts: list[str]) -> list[dict[str, Any]]:
        value = self._request("POST", "/v1/classify", {"texts": texts})
        if not isinstance(value, dict) or not isinstance(value.get("results"), list):
            raise VendorError("vendor classify response has an invalid shape")
        results = value["results"]
        if len(results) != len(texts) or not all(isinstance(item, dict) for item in results):
            raise VendorError("vendor classify response has an invalid result count")
        return results

    def chat(
        self, messages: list[dict[str, object]], tools: list[dict[str, object]]
    ) -> dict[str, Any]:
        value = self._request(
            "POST", "/v1/chat", {"messages": messages, "tools": tools}
        )
        if not isinstance(value, dict) or not isinstance(value.get("message"), dict):
            raise VendorError("vendor chat response has an invalid shape")
        return value["message"]
