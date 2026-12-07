"""The local safety gate shared by the native chat path and the inactive LangGraph node.

Rules run before any model classifier. A block here means no retrieval and no answer model.
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor

from app.core import perf
from app.core.config import settings
from app.pipeline.safety import PreSafetyDecision, SafetyLayer, _OTHER_MEMBER
from app.pipeline.safety_classifier import HeuristicMultilingualClassifier, model_safety_classifier_active

SAFETY_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="cura-safety")


class SafetyStage:
    def __init__(self, layer: SafetyLayer | None = None):
        self.layer = layer or SafetyLayer()

    def run(self, message: str, previous_user_message: str | None = None) -> PreSafetyDecision:
        return self.layer.check_input(message, previous_user_message)


def local_safety_decision(
    message: str, classifier_pool=None, previous_user_message: str | None = None
) -> tuple[PreSafetyDecision, Future | None]:
    """Return the rule decision and, when still open, a background classifier future."""
    classifier_future = None
    if model_safety_classifier_active():
        pre_safety = SafetyLayer(classifier=HeuristicMultilingualClassifier()).check_input(
            message, previous_user_message
        )
        if not pre_safety.blocked and classifier_pool is not None:
            classifier_future = classifier_pool.submit(SafetyStage().run, message, previous_user_message)
    else:
        with perf.stage("safety_precheck"):
            pre_safety = SafetyStage().run(message, previous_user_message)
    if not pre_safety.blocked and _OTHER_MEMBER.search(message or ""):
        pre_safety = PreSafetyDecision(
            blocked=True,
            answer="I can only use the health records for the member who is signed in. I can't show another person's results.",
            category="out_of_scope",
            flags=["member_isolation"],
        )
    return pre_safety, classifier_future


def join_model_classifier(pre_safety: PreSafetyDecision, future: Future | None, message: str) -> PreSafetyDecision:
    """Wait for the model classifier that was started beside routing.

    A timeout or outage keeps the rule decision and records that the classifier was unavailable.
    The caller must do this before any protected health read or answer-model call.
    """
    if future is None:
        return pre_safety
    try:
        return future.result(timeout=float(settings.safety_classifier_timeout_seconds) + 2)
    except Exception:  # noqa: BLE001 - keep the rule decision and flag the outage
        from app.pipeline.safety import SYMPTOM_HINT, apply_classifier_unavailable_policy, educational_symptom_question
        from app.pipeline.safety_messages import see_doctor_soon_message

        flags = [*(pre_safety.flags or []), "safety_classifier_unavailable"]
        if SYMPTOM_HINT.search(message or "") and not educational_symptom_question(message or ""):
            flags.append("symptom_caution")
            if not pre_safety.caution:
                pre_safety.caution = see_doctor_soon_message(getattr(pre_safety, "reply_language", None))
        pre_safety.flags = flags
        return apply_classifier_unavailable_policy(pre_safety, message or "")
