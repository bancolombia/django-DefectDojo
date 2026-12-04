from dojo.api_v2.scope.models import InputFlow
from dojo.authorization.authorization import Permissions
from dojo.engagement.queries import get_authorized_engagements
from dojo.models import DojoMeta

RETEST_FLOW_PREFIX = "vultracker.retest.flow."

def is_retest_metadata(name):
    return (
        isinstance(name, str)
        and name.lower().startswith(RETEST_FLOW_PREFIX)
    )

def replace_retest_flows(finding, flows):
    DojoMeta.objects.filter(
        finding=finding,
        name__istartswith=RETEST_FLOW_PREFIX,
    ).delete()

    DojoMeta.objects.bulk_create([
        DojoMeta(
            finding=finding,
            name=f"{RETEST_FLOW_PREFIX}{flow_id}",
            value=str(flow_id),
        )
        for flow_id in sorted({flow.id for flow in flows})
    ], batch_size=500)

def get_retest_flows(finding):
    if not finding.under_review:
        return InputFlow.objects.none()

    metadata = DojoMeta.objects.filter(
        finding=finding,
        name__istartswith=RETEST_FLOW_PREFIX,
    ).values_list("name", "value")

    flow_ids = []

    for name, value in metadata:
        if not value.isascii() or not value.isdecimal():
            continue

        if len(value) > 10:
            continue

        flow_id = int(value)

        if not 0 < flow_id <= 2147483647:
            continue

        if name != f"{RETEST_FLOW_PREFIX}{flow_id}":
            continue

        flow_ids.append(flow_id)

    return InputFlow.objects.filter(
        id__in=flow_ids,
        engagement=finding.test.engagement,
        engagement__in=get_authorized_engagements(
            Permissions.Input_Flow_View
        ),
    ).order_by("flowName")
