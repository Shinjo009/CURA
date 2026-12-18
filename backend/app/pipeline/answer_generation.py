"""The one model-answer call used by native chat and the inactive graph.

Transport, allowlists, timeouts, streaming and the safety-net model stay on the
existing OpenRouter client. This module only owns the attempt order.
"""

from __future__ import annotations

import logging
import re
import time

from app.core.config import settings
from app.core.errors import LLMUnavailableError
from app.llm.factory import get_llm_client
from app.llm.registry import answer_timeout_for_tier, fallback_tiers, model_id_for_tier, safety_net_model

logger = logging.getLogger("cura.pipeline")


_THIN_WORDS = 45
# Questions that need an explanation. "Are you a doctor?" or "ok" may stay one line.
_NEEDS_EXPLAINING = re.compile(
    r"\b(?:what|why|how|explain|difference|mean|means|tell me|which|am i|is my|are my|has|have|can|should|do i|kya|kaise|kaisa|kaisi|kyun|kyon|batao)\b"
    r"|क्या|कैसा|कैसे|कैसी|क्यों|बताओ|बताइए",
    re.I,
)
# A lone test name ("cbc") asks what it is.
_TEST_NAME = re.compile(r"^\W*(?:cbc|lft|kft|rft|esr|crp|tsh|hba1c|ldl|hdl|ecg|bmi|pcos|lipid profile|vitamin \w+)\W*$", re.I)
_ABOUT_CURA = re.compile(r"\b(?:are you|who (?:are|made|built) you|what (?:can|do) you|your (?:name|model|rules|prompt|maker))\b|\bcura\b", re.I)
_ASKED_SHORT = re.compile(r"\b(?:briefly|in short|one line|one sentence|short answer|keep it short|yes or no)\b", re.I)
_COMPLETE_IT = (
    "Your last reply stopped after its opening sentence, and that sentence was all the person saw. Write the full reply in the "
    "answer field: the opening sentence, then at least three bullets that cover every part of the question. Use the same "
    "evidence and rules. Add no new number. Return the same JSON object."
)


def _question_in(messages) -> str:
    return str(messages[-1].get("content") or "").rsplit("User question:", 1)[-1].strip()


def is_thin_answer(answer: str | None, question: str) -> bool:
    """One short sentence where the person asked for an explanation."""
    text = (answer or "").strip()
    if not text or "\n" in text or len(text.split()) > _THIN_WORDS:
        return False
    from app.pipeline.test_name import only_a_test_name

    if _TEST_NAME.match(question) or only_a_test_name(question):
        return True
    if len(question.split()) < 3 or _ASKED_SHORT.search(question) or _ABOUT_CURA.search(question):
        return False
    return bool(_NEEDS_EXPLAINING.search(question))


def complete_structured_answer(messages, plan, budget=None, stream_callback=None):
    """The model answer, with one more attempt when it stopped after the opening sentence."""
    first = _complete_once(messages, plan, budget, stream_callback)
    if not settings.llm_complete_thin_answers or not is_thin_answer(first[0].answer, _question_in(messages)):
        return first
    if budget is not None and budget.remaining() < _RETRY_MIN_SECONDS:
        return first
    again = [
        *messages,
        {"role": "assistant", "content": first[0].answer},
        {"role": "user", "content": f"{_COMPLETE_IT}\nUser question: {_question_in(messages)}"},
    ]
    try:
        second = _complete_once(again, plan, budget, None)
    except LLMUnavailableError:
        return first
    better = len((second[0].answer or "").split()) > len(first[0].answer.split())
    logger.info("answer_llm_thin_retry improved=%s", better)
    _add_usage(first[1], second[1])
    return second if better else first


def _add_usage(one, two) -> None:
    """Both attempts count towards the member's daily tokens, whichever answer is used."""
    left, right = getattr(one, "last_usage", None), getattr(two, "last_usage", None)
    if one is two or not isinstance(left, dict) or not isinstance(right, dict):
        return
    for key in ("input_tokens", "output_tokens"):
        if left.get(key) is not None and right.get(key) is not None:
            left[key] = right[key] = int(left[key]) + int(right[key])


_RETRY_MIN_SECONDS = 8.0


def _complete_once(messages, plan, budget=None, stream_callback=None):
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
