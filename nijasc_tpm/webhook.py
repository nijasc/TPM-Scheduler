"""Talking to Discord webhooks: validate, send, edit."""

from __future__ import annotations

import json
import os
import re
import socket
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, Tuple

from . import REPO_URL, __version__

USER_AGENT = "nijasc-tpm/%s (+%s)" % (__version__, REPO_URL)

_DISCORD_RE = re.compile(
    r"^https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/api(?:/v\d{1,2})?/webhooks/"
    r"\d{15,22}/[A-Za-z0-9._\-]{16,}(?:\?[A-Za-z0-9_=&%.\-]*)?$"
)
# Only honoured when NIJASC_TPM_ALLOW_LOCAL_WEBHOOK=1 (used by the test-suite).
_LOCAL_RE = re.compile(
    r"^http://127\.0\.0\.1:\d{2,5}/api/webhooks/\d+/[A-Za-z0-9._\-]+(?:\?[A-Za-z0-9_=&%.\-]*)?\Z"
)


def is_webhook_url(url: object) -> bool:
    if not isinstance(url, str):
        return False
    url = url.strip()
    if _DISCORD_RE.match(url):
        return True
    return os.environ.get("NIJASC_TPM_ALLOW_LOCAL_WEBHOOK") == "1" and bool(_LOCAL_RE.match(url))


def validate_webhook_url(url: object) -> str:
    """Return the cleaned URL or raise ValueError with a helpful message."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("the webhook URL is empty")
    cleaned = url.strip().strip("<>\"'")
    if not is_webhook_url(cleaned):
        raise ValueError(
            "that is not a Discord webhook URL; it should look like "
            "https://discord.com/api/webhooks/1234567890/AbCdEf…"
        )
    return cleaned


class WebhookError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status: Optional[int] = None,
        retryable: bool = False,
        retry_after: Optional[float] = None,
    ):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.retry_after = retry_after


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: the webhook token must not travel to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _split_query(url: str) -> Tuple[str, Dict[str, str]]:
    base, _, query = url.partition("?")
    params: Dict[str, str] = {}
    for part in query.split("&"):
        if "=" in part:
            key, _, value = part.partition("=")
            if key:
                params[key] = value
    return base.rstrip("/"), params


def _with_query(base: str, params: Dict[str, str]) -> str:
    if not params:
        return base
    return base + "?" + "&".join("%s=%s" % item for item in params.items())


class DiscordWebhook:
    def __init__(self, url: str, timeout: float = 15.0):
        self.url = validate_webhook_url(url)
        self.timeout = timeout
        self._base, params = _split_query(self.url)
        # Only thread_id is meaningful to keep (forum / thread webhooks).
        self._params = {k: v for k, v in params.items() if k == "thread_id"}

    def _request(self, method: str, url: str, payload: Optional[Dict[str, Any]]) -> Any:
        data = None
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with _OPENER.open(request, timeout=self.timeout) as response:
                body = response.read(1_000_000)
        except urllib.error.HTTPError as exc:
            raise self._http_error(exc) from None
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise WebhookError("could not reach Discord: %s" % reason, retryable=True) from None
        if not body:
            return None
        try:
            return json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            return None

    @staticmethod
    def _http_error(exc: urllib.error.HTTPError) -> WebhookError:
        status = exc.code
        retry_after: Optional[float] = None
        detail = ""
        try:
            raw = exc.read(100_000).decode("utf-8", "replace")
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                if isinstance(parsed.get("retry_after"), (int, float)):
                    retry_after = float(parsed["retry_after"])
                if isinstance(parsed.get("message"), str):
                    detail = parsed["message"]
        except (OSError, ValueError):
            pass
        finally:
            exc.close()
        if retry_after is None:
            header = exc.headers.get("Retry-After") if exc.headers else None
            try:
                retry_after = float(header) if header else None
            except ValueError:
                retry_after = None
        if status == 429:
            return WebhookError(
                "Discord is rate limiting this webhook", status=status, retryable=True,
                retry_after=retry_after if retry_after is not None else 5.0,
            )
        if status >= 500:
            return WebhookError("Discord had a server error (HTTP %d)" % status, status=status, retryable=True)
        if status in (401, 403, 404):
            return WebhookError(
                "Discord rejected the webhook (HTTP %d%s). It was probably deleted or the URL is wrong."
                % (status, ": " + detail if detail else ""),
                status=status,
            )
        return WebhookError(
            "Discord rejected the message (HTTP %d%s)" % (status, ": " + detail if detail else ""),
            status=status,
        )

    def send(self, payload: Dict[str, Any]) -> Optional[str]:
        """Post a message; returns its id so it can be edited later."""
        params = dict(self._params)
        params["wait"] = "true"
        result = self._request("POST", _with_query(self._base, params), payload)
        if isinstance(result, dict) and result.get("id") is not None:
            return str(result["id"])
        return None

    def edit(self, message_id: str, payload: Dict[str, Any]) -> None:
        if not re.fullmatch(r"\d{1,25}", str(message_id)):
            raise WebhookError("invalid message id")
        url = _with_query("%s/messages/%s" % (self._base, message_id), self._params)
        self._request("PATCH", url, payload)

    def info(self) -> Dict[str, Any]:
        """Fetch the webhook's own description (name, channel). Sends no message."""
        result = self._request("GET", self._base, None)
        return result if isinstance(result, dict) else {}
