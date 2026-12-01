"""Personal baselines from stored reports. The LLM never calculates these."""

from __future__ import annotations

from statistics import median

from app.contracts.blood import BloodReport
from app.contracts.common import MarkerFlag
from app.contracts.health_context import HealthContext
from app.contracts.personalization import (
    CompactLongitudinal,
    HealthStory,
    HealthStoryPattern,
    LongitudinalClass,
    PersonalBaseline,
)
from app.pipeline.health_domains import domain_for_entity
from app.pipeline.lab_parameters import display_name_for
from app.pipeline.personal_selection import measurements_for_key

_ABNORMAL = {MarkerFlag.low, MarkerFlag.high, MarkerFlag.critical}


def _flag(marker) -> MarkerFlag:
    raw = getattr(marker, "flag", None)
    if isinstance(raw, MarkerFlag):
        return raw
    try:
        return MarkerFlag(str(raw))
    except ValueError:
        return MarkerFlag.unknown


def _improved(previous_flag: MarkerFlag, key: str, previous: float, current: float) -> bool | None:
    if previous == current:
        return None
    if key in {"hdl", "egfr"}:
        return current > previous
    if previous_flag == MarkerFlag.low:
        return current > previous
    if previous_flag in {MarkerFlag.high, MarkerFlag.critical}:
        return current < previous
    return current < previous if current != previous else None


def classify_series(key: str, values: list[tuple[float, MarkerFlag]]) -> LongitudinalClass:
    if not values:
        return LongitudinalClass.no_longitudinal_data
    latest_value, latest_flag = values[-1]
    latest_abn = latest_flag in _ABNORMAL
    if len(values) == 1:
        return LongitudinalClass.newly_available
    prev_value, prev_flag = values[-2]
    prev_abn = prev_flag in _ABNORMAL
    improved = _improved(prev_flag, key, prev_value, latest_value)
    if latest_abn and not prev_abn:
        return LongitudinalClass.newly_abnormal
    if latest_abn and prev_abn:
        if improved is True:
            return LongitudinalClass.improved_but_still_abnormal
        return LongitudinalClass.persistently_abnormal
    if not latest_abn and prev_abn:
        return LongitudinalClass.returned_to_range
    if not latest_abn and not prev_abn:
        if prev_value:
            relative = abs(latest_value - prev_value) / abs(prev_value)
            if relative < 0.05:
                return LongitudinalClass.stable
        if improved is True:
            return LongitudinalClass.improved
        if improved is False:
            return LongitudinalClass.worsened
        return LongitudinalClass.stable
    if improved is True:
        return LongitudinalClass.improved
    if improved is False:
        return LongitudinalClass.worsened
    return LongitudinalClass.stable


def build_baselines(reports: list[BloodReport] | None, keys: list[str] | None = None) -> list[PersonalBaseline]:
    ordered = list(reports or [])
    if not ordered:
        return []
    wanted = list(keys or [])
    if not wanted:
        latest = max(ordered, key=lambda r: (r.report_date, r.report_id))
        wanted = [m.key for m in latest.markers if m.key and m.value is not None]
    out: list[PersonalBaseline] = []
    seen: set[str] = set()
    for key in wanted:
        if key in seen:
            continue
        seen.add(key)
        hits = measurements_for_key(ordered, key)
        if not hits:
            continue
        series = [(float(m.value), _flag(m)) for _, m in hits if m.value is not None]
        if not series:
            continue
        latest_report, latest = hits[-1]
        previous = hits[-2][1] if len(hits) >= 2 else None
        delta, pct, direction = compute_trend(
            previous.value if previous is not None else None,
            latest.value,
        )
        numbers = [item[0] for item in series]
        hist_median = round(float(median(numbers[:-1])), 4) if len(numbers) >= 3 else None
        near = None
        if hist_median is not None and latest.value is not None and hist_median:
            near = abs(float(latest.value) - hist_median) / abs(hist_median) <= 0.08
        classification = classify_series(key, series)
        out.append(
            PersonalBaseline(
                entity=key,
                latest=float(latest.value) if latest.value is not None else None,
                previous=float(previous.value) if previous is not None and previous.value is not None else None,
                absolute_change=delta,
                percentage_change=pct,
                direction=direction if len(hits) >= 2 else None,
                historical_median=hist_median,
                observations=len(series),
                near_personal_baseline=near,
                newly_abnormal=classification == LongitudinalClass.newly_abnormal,
                persistent_abnormality=classification
                in {
                    LongitudinalClass.persistently_abnormal,
                    LongitudinalClass.improved_but_still_abnormal,
                },
                classification=classification,
                latest_flag=_flag(latest).value,
                previous_flag=_flag(previous).value if previous is not None else None,
                unit=latest.unit,
            )
        )
    return out

from app.contracts.health_context import Comparison


def compute_trend(previous: float | None, current: float | None) -> tuple[float | None, float | None, str | None]:
    if previous is None or current is None:
        return None, None, "unavailable"
    try:
        prev = float(previous)
        curr = float(current)
    except (TypeError, ValueError):
        return None, None, "unavailable"
    delta = curr - prev
    if prev == 0:
        pct = None
    else:
        pct = round((delta / prev) * 100, 2)
    if delta > 0:
        direction = "increased"
    elif delta < 0:
        direction = "decreased"
    else:
        direction = "unchanged"
    return round(delta, 4), pct, direction


def comparison(
    topic: str,
    previous_value: float | None,
    current_value: float | None,
    previous_report_id: str | None = None,
    current_report_id: str | None = None,
    previous_date=None,
    current_date=None,
) -> Comparison:
    delta, pct, direction = compute_trend(previous_value, current_value)
    return Comparison(
        topic=topic,
        previous_value=previous_value,
        current_value=current_value,
        previous_report_id=previous_report_id,
        current_report_id=current_report_id,
        previous_date=previous_date,
        current_date=current_date,
        absolute_delta=delta,
        percentage_change=pct,
        direction=direction,
    )

_CHANGE = {
    LongitudinalClass.newly_abnormal,
    LongitudinalClass.persistently_abnormal,
    LongitudinalClass.improved_but_still_abnormal,
    LongitudinalClass.returned_to_range,
    LongitudinalClass.worsened,
    LongitudinalClass.improved,
}


def compact_longitudinal(
    reports: list[BloodReport] | None,
    *,
    keys: list[str] | None = None,
    baselines: list[PersonalBaseline] | None = None,
    cap: int = 12,
) -> CompactLongitudinal:
    rows = baselines if baselines is not None else build_baselines(reports, keys)
    ranked = sorted(
        rows,
        key=lambda item: (
            0 if item.classification in _CHANGE else 1,
            0 if item.latest_flag in {"low", "high", "critical"} else 1,
            item.entity,
        ),
    )[:cap]
    latest: dict[str, float | str] = {}
    previous: dict[str, float | str] = {}
    summary: list[str] = []
    for item in ranked:
        if item.latest is not None:
            latest[item.entity] = item.latest
        if item.previous is not None:
            previous[item.entity] = item.previous
        label = display_name_for(item.entity)
        summary.append(_line(label, item))
    return CompactLongitudinal(latest=latest, important_previous=previous, trend_summary=summary)


def _line(label: str, item: PersonalBaseline) -> str:
    cls = item.classification
    if cls == LongitudinalClass.improved_but_still_abnormal:
        return f"{label} → improved, still {item.latest_flag}"
    if cls == LongitudinalClass.persistently_abnormal:
        return f"{label} → remains {item.latest_flag}"
    if cls == LongitudinalClass.newly_abnormal:
        return f"{label} → newly {item.latest_flag}"
    if cls == LongitudinalClass.returned_to_range:
        return f"{label} → returned to range"
    if cls == LongitudinalClass.improved:
        return f"{label} → improved"
    if cls == LongitudinalClass.worsened:
        return f"{label} → worsened"
    if cls == LongitudinalClass.stable:
        flag = " and in range" if item.latest_flag == "normal" else ""
        return f"{label} → stable{flag}"
    if cls == LongitudinalClass.newly_available:
        return f"{label} → newly available"
    return f"{label} → no longitudinal data"


_STORY_ABNORMAL = {MarkerFlag.low, MarkerFlag.high, MarkerFlag.critical, "low", "high", "critical"}


def build_health_story(
    context: HealthContext,
    baselines: list[PersonalBaseline] | None = None,
) -> HealthStory:
    rows = baselines if baselines is not None else list(context.baselines or [])
    by_entity = {item.entity: item for item in rows}
    groups: dict[str, list[str]] = {}
    stable: list[str] = []
    improving: list[str] = []
    worsening: list[str] = []
    new_findings: list[str] = []
    returned: list[str] = []
    for marker in context.markers or []:
        key = marker.key
        if not key:
            continue
        domain = domain_for_entity(key)
        code = domain.code if domain else "other"
        flag = getattr(getattr(marker, "flag", None), "value", getattr(marker, "flag", None))
        baseline = by_entity.get(key)
        if flag in _STORY_ABNORMAL:
            groups.setdefault(code, []).append(key)
        elif str(flag) == "normal":
            if code not in stable:
                stable.append(code)
        if baseline:
            if baseline.classification in {
                LongitudinalClass.improved,
                LongitudinalClass.improved_but_still_abnormal,
                LongitudinalClass.returned_to_range,
            }:
                if key not in improving:
                    improving.append(key)
            if baseline.classification == LongitudinalClass.worsened:
                worsening.append(key)
            if baseline.classification == LongitudinalClass.newly_abnormal:
                new_findings.append(f"{key}_{baseline.latest_flag or 'abnormal'}")
            if baseline.classification == LongitudinalClass.returned_to_range:
                returned.append(key)
    persistent = [
        HealthStoryPattern(domain=code, supporting_entities=list(dict.fromkeys(keys))[:6])
        for code, keys in groups.items()
        if len(keys) >= 2
        or any(by_entity.get(key) and by_entity[key].persistent_abnormality for key in keys)
    ]
    missing = []
    profile_keys = {"bmi", "waist", "activity", "sleep", "diet"}
    for item in context.missing or []:
        key = getattr(item, "key", None) or ""
        if key in profile_keys:
            continue
        name = getattr(item, "name", None) or key
        if name:
            missing.append(str(name))
    if "ferritin" not in {m.key for m in context.markers or []} and any(
        m.key in {"hemoglobin", "mcv", "mch", "iron"} and str(getattr(getattr(m, "flag", None), "value", m.flag)) == "low"
        for m in context.markers or []
    ):
        if "ferritin" not in [display_name_for("ferritin")] and "ferritin" not in missing:
            missing.insert(0, "ferritin")
    return HealthStory(
        stable_reassuring=stable[:8],
        persistent_patterns=persistent[:4],
        improving=improving[:6],
        worsening=worsening[:6],
        new_findings=new_findings[:6],
        important_missing=list(dict.fromkeys(missing))[:6],
        returned_to_range=returned[:6],
    )
