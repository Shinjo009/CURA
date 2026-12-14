"""The one model-answer call used by native chat and the inactive graph.

Transport, allowlists, timeouts, streaming and the safety-net model stay on the
existing OpenRouter client. This module only owns the attempt order.
"""

from __future__ import annotations

import logging
import time

from app.core.config import settings
from app.core.errors import LLMUnavailableError
from app.llm.factory import get_llm_client
from app.llm.registry import answer_timeout_for_tier, fallback_tiers, model_id_for_tier, safety_net_model

logger = logging.getLogger("cura.pipeline")


def complete_structured_answer(messages, plan, budget=None, stream_callback=None):
    """Return (structured output, client, tier, used_fallback). Raises when every model fails."""
    from app.llm.openrouter_policy import openrouter_policy
    from app.pipeline.dlp import SecurityBlockedError

    policy = openrouter_policy()
    policy.assert_privacy_for_health(personal_health=bool(plan.needs_personal_data))
    last_error = None
    remaining = budget.remaining() if budget is not None else float(settings.llm_timeout_seconds)
    tried: set[str] = set()
    tier = None
    draft_emitted = False
    for index, tier in enumerate(fallback_tiers(plan.answer_model_tier, plan.complexity_score)):
        tried.add(model_id_for_tier(tier))
        timeout = min(float(settings.llm_timeout_seconds), remaining, answer_timeout_for_tier(tier))
        if budget is not None:
            timeout = budget.timeout_for(timeout)
        if timeout < 0.5:
            break
        try:
            client = get_llm_client(
                model_tier=tier.value,
                timeout=timeout,
                personal_health=bool(plan.needs_personal_data),
            )
        except LLMUnavailableError:
            last_error = LLMUnavailableError("LLM model is not on the approved allowlist")
            break
        started = time.perf_counter()
        try:
            if stream_callback is not None and not draft_emitted:
                client.answer_delta_callback = stream_callback
            result = client.complete_structured(messages)
            draft_emitted = draft_emitted or bool(getattr(client, "_answer_streamed", False))
            logger.info(
                "answer_llm tier=%s model=%s provider=%s fallback=%s latency_ms=%s",
                tier.value,
                client.model,
                client.provider,
                index > 0,
                int((time.perf_counter() - started) * 1000),
            )
            return result, client, tier, index > 0
        except SecurityBlockedError as exc:
            logger.warning("answer_llm_blocked_secret_scan")
            raise LLMUnavailableError("LLM request blocked by privacy policy") from exc
        except LLMUnavailableError as exc:
            last_error = exc
            draft_emitted = draft_emitted or bool(getattr(client, "_answer_streamed", False))
            remaining = budget.remaining() if budget is not None else remaining
            logger.warning(
                "answer_llm_unavailable tier=%s model=%s fallback_reason=%s latency_ms=%s",
                tier.value,
                client.model,
                str(exc),
                int((time.perf_counter() - started) * 1000),
            )
    net = _safety_net(messages, plan, budget, tried, tier, last_error, remaining, stream_callback if not draft_emitted else None)
    if net is not None:
        return net
    raise last_error or LLMUnavailableError("LLM request failed")


def _safety_net(messages, plan, budget, tried, tier, last_error, remaining, stream_callback=None):
    from app.pipeline.dlp import SecurityBlockedError

    model = safety_net_model(tried)
    if model is None or tier is None or last_error is None:
        return None
    timeout = min(float(settings.llm_timeout_seconds), remaining, answer_timeout_for_tier(tier))
    if budget is not None:
        timeout = budget.timeout_for(timeout)
    if timeout < 2.0:
        return None
    try:
        client = get_llm_client(model=model, timeout=timeout, personal_health=bool(plan.needs_personal_data))
        if stream_callback is not None:
            client.answer_delta_callback = stream_callback
        result = client.complete_structured(messages)
    except SecurityBlockedError as exc:
        raise LLMUnavailableError("LLM request blocked by privacy policy") from exc
    except LLMUnavailableError as exc:
        logger.warning("answer_llm_safety_net_failed model=%s reason=%s", model, str(exc))
        return None
    logger.warning("answer_llm_safety_net_used model=%s", model)
    return result, client, tier, True
