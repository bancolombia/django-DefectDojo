import logging
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Case, Count, F, Func, Q, TextField, Value, When
from django.db.models.functions import Trim
from django.utils import timezone

logger = logging.getLogger(__name__)

TWISTLOCK_CSV_TYPE_MARKER = "<p><strong>Type:</strong> "
TWISTLOCK_JSON_TYPE_MARKER = "<p> Type: "
UNCLASSIFIED_TYPE = "Sin Type"
SEVERITY_BUCKETS = ("critical", "high", "medium", "low", "info", "unknown")


def _twistlock_type_after(marker):
    value = F("description")
    for separator, part in ((marker, 2), ("<", 1), ("\n", 1), ("\r", 1)):
        value = Func(
            value,
            Value(separator),
            Value(part),
            function="split_part",
            output_field=TextField(),
        )
    return Trim(value)


def get_finding_type_metrics(findings, filters):
    """Aggregate authorized findings, extracting Type from Twistlock reports."""
    for parameter, field in (
        ("product_type_id", "test__engagement__product__prod_type_id"),
        ("product_id", "test__engagement__product_id"),
        ("engagement_id", "test__engagement_id"),
        ("start_date", "date__gte"),
        ("end_date", "date__lte"),
    ):
        if parameter in filters:
            findings = findings.filter(**{field: filters[parameter]})

    raw_type = Case(
        When(
            test__test_type__name="Twistlock Image Scan",
            then=Case(
                When(
                    description__contains=TWISTLOCK_CSV_TYPE_MARKER,
                    then=_twistlock_type_after(TWISTLOCK_CSV_TYPE_MARKER),
                ),
                When(
                    description__contains=TWISTLOCK_JSON_TYPE_MARKER,
                    then=_twistlock_type_after(TWISTLOCK_JSON_TYPE_MARKER),
                ),
                default=Value(None),
                output_field=TextField(),
            ),
        ),
        default=Value(None),
        output_field=TextField(),
    )
    grouped = (
        findings.filter(active=True, duplicate=False)
        .order_by()
        .annotate(raw_type=raw_type)
        .annotate(finding_type=Case(
            When(
                Q(raw_type__isnull=True)
                | Q(raw_type="")
                | Q(raw_type__iexact="none")
                | Q(raw_type__iexact="null"),
                then=Value(UNCLASSIFIED_TYPE),
            ),
            default=F("raw_type"),
            output_field=TextField(),
        ))
        .values("finding_type", "severity")
        .annotate(findings=Count("id"))
        .order_by()
    )

    rows = {}
    total = 0
    for group in grouped:
        finding_type = group["finding_type"]
        row = rows.setdefault(finding_type, {
            "type": finding_type,
            "findings": 0,
            "severity": dict.fromkeys(SEVERITY_BUCKETS, 0),
        })
        count = group["findings"]
        row["findings"] += count
        total += count
        severity = (group["severity"] or "").lower()
        row["severity"][severity if severity in SEVERITY_BUCKETS else "unknown"] += count

    for row in rows.values():
        row["percentage"] = float(
            (Decimal(row["findings"]) * 100 / Decimal(total)).quantize(
                Decimal("0.1"),
                rounding=ROUND_HALF_UP,
            ),
        )

    unclassified = rows.get(UNCLASSIFIED_TYPE, {}).get("findings", 0)
    return {
        "total_findings": total,
        "classified_findings": total - unclassified,
        "unclassified_findings": unclassified,
        "generated_at": timezone.now(),
        "filters": filters,
        "results": sorted(rows.values(), key=lambda row: (-row["findings"], row["type"])),
    }


def add_findings_metrics(user_data,
                         status,
                         finding,
                         exclude_field):
    logger.debug(
        f"METRICS IA RECOMMENDATION: {finding.id} "
        f"with status {status} to user {user_data.get('username')}")

    if "findings" not in exclude_field:
        if finding_data := user_data["findings"].get(finding.id):
            finding_data["like"] = status
        else:
            finding_data = {
                "title": finding.title,
                "last_updated": finding.ia_recommendation["data"].get("last_modified", ""),
                "like": status,
                "engagement": finding.test.engagement.name,
                "product": finding.test.engagement.product.name,
                "product_type": finding.test.engagement.product.prod_type.name,
            }
            user_data["findings"][finding.id] = finding_data
    user_data["interaction_counter"] += 1
    user_data["like_counter"] += 1 if status is True else 0
    user_data["dislike_counter"] += 1 if status is False else 0

    return user_data


def apply_filter(finding, **kwargs):
    """
    Filters a finding based on the provided date range.
    Args:
        finding: The finding to filter.
        kwargs: Dictionary containing 'start_date' and/or 'end_date'.
    Returns:
        bool: True if the finding matches the filter criteria, False otherwise.
    """
    last_modified = finding.ia_recommendation["data"].get("last_modified", None)

    if not last_modified:
        return False

    try:
        last_modified_date = datetime.strptime(last_modified, "%Y-%m-%d").date()
    except ValueError:
        logger.error(f"Invalid date format for last_modified: {last_modified}")
        return False

    start_date = kwargs.get("start_date")
    end_date = kwargs.get("end_date")

    if start_date and end_date:
        return start_date <= last_modified_date <= end_date
    elif start_date:
        return last_modified_date >= start_date
    elif end_date:
        return last_modified_date <= end_date

    return True


def get_metrics_ia_recommendation(
        data,
        finding,
        flag_counter=True,
        exclude_field=[]):

    status = finding.ia_recommendation["data"].get("like_status", None)
    username = finding.ia_recommendation["data"].get("user", None)
    if user_data := data["users"].get(username):
        user_data = add_findings_metrics(
            user_data,
            status,
            finding,
            exclude_field)
    else:
        data["users"][username] = {
            "interaction_counter": 0,
            "like_counter": 0,
            "dislike_counter": 0,
            "findings": {}
        }
        data = get_metrics_ia_recommendation(
            data,
            finding,
            flag_counter=False,
            exclude_field=exclude_field)

    if flag_counter:
        data["interaction_counter"] += 1
        if status is True:
            data["like_counter"] += 1
        if status is False:
            data["dislike_counter"] += 1

    return data
