"""MedGemma 2 on Supershyft's own server.

The model runs under vLLM, which speaks the OpenAI chat format. Requests go only to the configured
server, and only to an https address or to a private network address, so health data cannot be sent
over plain http across the internet. MedGemma is used for reading reports and checking numbers,
never to write what a member reads.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import logging
from urllib.parse import urlparse

from app.core.config import settings
from app.core.http import get_http_client

logger = logging.getLogger("cura.medgemma")


class MedGemmaUnavailable(RuntimeError):
    pass


_PRIVATE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fd00::/8")]


def _private_host(host: str) -> bool:
    if host in {"localhost"} or host.endswith(".internal") or host.endswith(".local"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or any(address in network for network in _PRIVATE)


def safe_base_url(raw: str | None) -> str | None:
    """The server address, or None when it is missing or would send data unencrypted over the internet."""
    url = (raw or "").strip().rstrip("/")
    if not url:
        return None
    parsed = urlparse(url)
    if not parsed.hostname or parsed.scheme not in {"https", "http"}:
        return None
    if parsed.scheme == "http" and not _private_host(parsed.hostname):
        logger.error("medgemma status=refused reason=plain_http_public_host")
        return None
    return url[:-3] if url.endswith("/v1") else url


def configured() -> bool:
    return safe_base_url(settings.medgemma_base_url) is not None


def chat(
    messages: list[dict],
    *,
    max_tokens: int = 800,
    json_mode: bool = False,
    timeout: float | None = None,
    client=None,
) -> str:
    base = safe_base_url(settings.medgemma_base_url)
    if base is None:
        raise MedGemmaUnavailable("not_configured")
    body: dict = {
        "model": settings.medgemma_model,
        "messages": messages,
        "temperature": 0,
        "max_tokens": max_tokens,
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {settings.medgemma_api_key}"} if settings.medgemma_api_key else {}
    try:
        response = (client or get_http_client()).post(
            f"{base}/v1/chat/completions",
            headers=headers,
            json=body,
            timeout=timeout or settings.medgemma_timeout_seconds,
        )
        response.raise_for_status()
        text = response.json()["choices"][0]["message"]["content"] or ""
    except Exception as exc:  # noqa: BLE001 - timeout, refused, bad response
        logger.warning("medgemma status=failed error=%s", type(exc).__name__)
        raise MedGemmaUnavailable(type(exc).__name__) from exc
    return text.strip()


def chat_json(messages: list[dict], **kwargs) -> dict:
    raw = chat(messages, json_mode=True, **kwargs)
    if raw.startswith("```"):
        raw = raw.strip("`").removeprefix("json").strip()
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MedGemmaUnavailable("bad_json") from exc
    if not isinstance(value, dict):
        raise MedGemmaUnavailable("bad_json")
    return value


def image_part(png: bytes) -> dict:
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}}
