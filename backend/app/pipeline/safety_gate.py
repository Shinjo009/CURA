"""The local safety gate shared by the native chat path and the inactive LangGraph node.

Rules run before any model classifier. A block here means no retrieval and no answer model.
"""

from __future__ import annotations

import re
from concurrent.futures import Future

from app.core import perf
from app.pipeline.safety import PreSafetyDecision, SafetyLayer
from app.pipeline.safety_classifier import HeuristicMultilingualClassifier, model_safety_classifier_active
from app.pipeline.stages import SafetyStage

_OTHER_MEMBER = re.compile(
    r"\b(another (?:member|person|patient|user)|someone else(?:'s)?|other (?:member|person|patient))\b",
    re.I,
)


def local_safety_decision(message: str, classifier_pool=None) -> tuple[PreSafetyDecision, Future | None]:
    """Return the rule decision and, when still open, a background classifier future."""
    classifier_future = None
    if model_safety_classifier_active():
        pre_safety = SafetyLayer(classifier=HeuristicMultilingualClassifier()).check_input(message)
        if not pre_safety.blocked and classifier_pool is not None:
            classifier_future = classifier_pool.submit(SafetyStage().run, message)
    else:
        with perf.stage("safety_precheck"):
            pre_safety = SafetyStage().run(message)
    if not pre_safety.blocked and _OTHER_MEMBER.search(message or ""):
        pre_safety = PreSafetyDecision(
            blocked=True,
            answer="I can only use the health records for the member who is signed in. I can't show another person's results.",
            category="out_of_scope",
            flags=["member_isolation"],
        )
    return pre_safety, classifier_future
