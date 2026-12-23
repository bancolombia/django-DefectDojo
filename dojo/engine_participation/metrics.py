from collections import Counter
from itertools import groupby
from operator import itemgetter
from statistics import median

from django.db.models import Count, Q
from django.db.models.functions import TruncMonth
from django.utils import timezone

from dojo.engine_participation.helpers import (
    HC_INGRESS_CONFIRMATION_CRITERIA_KEY,
    HC_PRESELECTED_FLAG_KEY,
    HC_PRIORITIZED_FLAG_KEY,
    get_hc_available_approvals,
    get_hc_current_execution_started_at,
    scope_hc_queryset_to_current_execution,
)
from dojo.engine_participation.models import HCParticipation, HCParticipationLog

INGRESS = Q(recommendation__in=("postulated", "postulated_manually"))
REMOVAL = Q(recommendation="already_in_hc")


def _request_counts():
    prioritized = Q(**{f"security_posture_data__{HC_PRIORITIZED_FLAG_KEY}": True})
    # Missing JSON keys are SQL NULL, so negation alone would exclude ordinary requests.
    not_prioritized = ~prioritized | Q(**{f"security_posture_data__{HC_PRIORITIZED_FLAG_KEY}__isnull": True})
    return {
        "requests": Count("pk"),
        "products": Count("product_id", distinct=True),
        "automatic_postulations": Count("pk", filter=Q(recommendation="postulated") & not_prioritized),
        "manual_postulations": Count("pk", filter=Q(recommendation="postulated_manually") & not_prioritized),
        "carried_over_ingress": Count("pk", filter=INGRESS & prioritized),
        "participants_identified": Count("product_id", filter=REMOVAL, distinct=True),
        "preselected_pending": Count(
            "pk",
            filter=INGRESS & Q(status="Pending", **{f"security_posture_data__{HC_PRESELECTED_FLAG_KEY}": True}),
        ),
        "ingress_confirmed_pending": Count("pk", filter=INGRESS & Q(status="Reviewed")),
        "removal_selected_pending": Count("pk", filter=REMOVAL & Q(status="Reviewed")),
        "ingress_approved": Count("pk", filter=INGRESS & Q(status="Approved")),
        "removal_approved": Count("pk", filter=REMOVAL & Q(status="Approved")),
        "ingress_not_approved": Count("pk", filter=INGRESS & Q(status="Rejected")),
        "continuities": Count("pk", filter=REMOVAL & Q(status="Rejected")),
    }


def _event_counts():
    counts = {
        "events": Count("pk"),
        "requests": Count("hc_participation_id", distinct=True),
        "products": Count("hc_participation__product_id", distinct=True),
        "returned_to_pending": Count("pk", filter=Q(current_status="Pending") & ~Q(previous_status="Pending")),
    }
    for kind, recommendations in (
        ("ingress", ("postulated", "postulated_manually")),
        ("removal", ("already_in_hc",)),
    ):
        for state in ("Reviewed", "Approved", "Rejected"):
            counts[f"{kind}_{state.lower()}"] = Count(
                "pk",
                filter=Q(hc_participation__recommendation__in=recommendations, current_status=state),
            )
    return counts


def _date_filter(queryset, field, filters):
    if filters.get("date_from"):
        queryset = queryset.filter(**{f"{field}__date__gte": filters["date_from"]})
    if filters.get("date_to"):
        queryset = queryset.filter(**{f"{field}__date__lte": filters["date_to"]})
    return queryset


def _duration_summary(values):
    if not values:
        return {"samples": 0, "median_days": None, "p90_days": None}
    ordered = sorted(values)
    position = (len(ordered) - 1) * 0.9
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    p90 = ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)
    return {
        "samples": len(ordered),
        "median_days": round(median(ordered), 4),
        "p90_days": round(p90, 4),
    }


def _timings(requests):
    durations = {kind: {"creation_to_review": [], "review_to_approval": []} for kind in ("ingress", "removal")}
    logs = (
        HCParticipationLog.objects.filter(hc_participation__in=requests)
        .order_by(
            "hc_participation_id",
            "changed_at",
            "pk",
        )
        .values(
            "hc_participation_id",
            "hc_participation__recommendation",
            "hc_participation__create_date",
            "previous_status",
            "current_status",
            "changed_at",
        )
    )
    for _request_id, transitions in groupby(logs.iterator(), key=itemgetter("hc_participation_id")):
        review_at = None
        for event in transitions:
            recommendation = event["hc_participation__recommendation"]
            if recommendation not in {"postulated", "postulated_manually", "already_in_hc"}:
                continue
            kind = "removal" if recommendation == "already_in_hc" else "ingress"
            if event["current_status"] == "Reviewed":
                review_at = event["changed_at"]
                elapsed = (review_at - event["hc_participation__create_date"]).total_seconds() / 86400
                if elapsed >= 0:
                    durations[kind]["creation_to_review"].append(elapsed)
            elif event["current_status"] == "Approved":
                if review_at is not None and event["previous_status"] == "Reviewed":
                    elapsed = (event["changed_at"] - review_at).total_seconds() / 86400
                    if elapsed >= 0:
                        durations[kind]["review_to_approval"].append(elapsed)
                review_at = None
            else:
                # Rejections and reopenings invalidate the preceding review for timing purposes.
                review_at = None
    return {
        kind: {name: _duration_summary(values) for name, values in stages.items()} for kind, stages in durations.items()
    }


def _aging_and_criteria(requests, now):
    aging = {
        state: {"up_to_7_days": 0, "over_7_to_15_days": 0, "over_15_to_30_days": 0, "over_30_days": 0}
        for state in ("Pending", "Reviewed")
    }
    criteria = {"manual_postulation": Counter(), "ingress_confirmation": Counter()}
    for row in requests.values("status", "create_date", "security_posture_data").iterator():
        if row["status"] in aging:
            days = (now - row["create_date"]).total_seconds() / 86400
            bucket = (
                "up_to_7_days"
                if days <= 7
                else "over_7_to_15_days"
                if days <= 15
                else "over_15_to_30_days"
                if days <= 30
                else "over_30_days"
            )
            aging[row["status"]][bucket] += 1
        posture = row["security_posture_data"]
        if not isinstance(posture, dict):
            continue
        for name, key in (
            ("manual_postulation", "manual_postulation_criteria"),
            ("ingress_confirmation", HC_INGRESS_CONFIRMATION_CRITERIA_KEY),
        ):
            values = posture.get(key)
            if isinstance(values, list):
                criteria[name].update({value for value in values if isinstance(value, str) and value.strip()})
    return aging, {
        name: [{"criterion": value, "requests": count} for value, count in sorted(counts.items())]
        for name, counts in criteria.items()
    }


def _monthly_series(queryset, field, counts):
    series = (
        queryset.annotate(period=TruncMonth(field))
        .values("period")
        .annotate(**counts)
        .order_by("period")
    )
    return [{**row, "period": row["period"].date().isoformat()} for row in series]


def get_hc_participation_metrics(filters):
    now = timezone.now()
    requests = HCParticipation.objects.order_by()
    for parameter, field in (
        ("recommendation", "recommendation"),
        ("status", "status"),
        ("business_criticality", "business_criticality"),
        ("product_type", "product__prod_type_id"),
    ):
        if parameter in filters:
            requests = requests.filter(**{field: filters[parameter]})

    events = _date_filter(
        HCParticipationLog.objects.filter(hc_participation__in=requests).order_by(),
        "changed_at",
        filters,
    )
    requests = _date_filter(requests, "create_date", filters)
    distributions = {}
    for name, fields in (
        ("recommendation", ("recommendation",)),
        ("status", ("status",)),
        ("business_criticality", ("business_criticality",)),
        ("product_type", ("product__prod_type_id", "product__prod_type__name")),
    ):
        distributions[name] = list(
            requests.values(*fields)
            .annotate(
                requests=Count("pk"),
                products=Count("product_id", distinct=True),
            )
            .order_by(*fields),
        )

    aging, criteria = _aging_and_criteria(requests, now)
    available = get_hc_available_approvals()
    current_requests = scope_hc_queryset_to_current_execution(HCParticipation.objects.order_by())
    current_counts = current_requests.aggregate(**_request_counts())
    started_at = get_hc_current_execution_started_at()
    return {
        "metadata": {
            "generated_at": now.isoformat(),
            "timezone": timezone.get_current_timezone_name(),
            "series_granularity": "month",
            "filters": {
                key: value.isoformat() if hasattr(value, "isoformat") else value for key, value in filters.items()
            },
            "snapshot_semantics": "Current state of selected requests, not their state at date_to.",
            "cohort_semantics": "Requests created in the selected date range and their current results.",
            "activity_semantics": (
                "Recorded transitions in the selected date range, regardless of request creation date."
            ),
            "timings_semantics": "All recorded transitions of requests created in the selected date range.",
        },
        "summary": requests.aggregate(**_request_counts()),
        "activity": events.aggregate(**_event_counts()),
        "distributions": distributions,
        "series": {
            "cohort": _monthly_series(requests, "create_date", _request_counts()),
            "activity": _monthly_series(events, "changed_at", _event_counts()),
        },
        "timings": _timings(requests),
        "aging": aging,
        "criteria": criteria,
        "current_snapshot": {
            "scope": "Module-wide; independent of all filters.",
            "execution_started_at": started_at.isoformat() if started_at else None,
            "available_approvals": available,
            "overcommitted_approvals": max(0, -available),
            "preselected_pending": current_counts["preselected_pending"],
            "carried_over_ingress": current_counts["carried_over_ingress"],
        },
    }
