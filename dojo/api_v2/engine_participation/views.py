import logging

from django.conf import settings
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiExample, extend_schema
from rest_framework import status
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from dojo.api_v2.engine_participation.serializers import (
    DeleteHCParticipationRecordsRequestSerializer,
    HCParticipationMetricsFilterSerializer,
    HCParticipationMetricsResponseSerializer,
    ReturnHCParticipationToPendingRequestSerializer,
)
from dojo.api_v2.permissions import UserHasPermissionMetricsPanel
from dojo.api_v2.utils import http_response
from dojo.engine_participation.helpers import (
    InvalidHCParticipationTransition,
    delete_hc_participation_records_by_date_range,
    finalize_pending_hc_participation_requests,
    return_hc_participation_to_pending,
    run_hc_participation_evaluation,
)
from dojo.engine_participation.metrics import get_hc_participation_metrics
from dojo.engine_participation.models import HCParticipation

logger = logging.getLogger(__name__)


class HCParticipationMetricsAPIView(APIView):
    permission_classes = (IsAuthenticated, UserHasPermissionMetricsPanel)
    parser_classes = (JSONParser,)
    http_method_names = ["post", "options"]

    @extend_schema(
        request=HCParticipationMetricsFilterSerializer,
        responses={status.HTTP_200_OK: HCParticipationMetricsResponseSerializer},
        examples=[
            OpenApiExample(
                "Monthly postulations and activity",
                value={"date_from": "2026-11-01", "date_to": "2026-11-30"},
                request_only=True,
                description="Both monthly perspectives for November, without selecting a perspective or grouping.",
            ),
            OpenApiExample(
                "Filter both perspectives",
                value={
                    "date_from": "2026-11-01",
                    "date_to": "2026-11-30",
                    "recommendation": "postulated_manually",
                    "status": "Reviewed",
                    "business_criticality": "high",
                    "product_type": 12,
                },
                request_only=True,
                description="All six optional filters. Categorical filters constrain requests in both perspectives.",
            ),
        ],
        description=(
            "Read-only participation metrics queried via POST with a JSON filter object. "
            "Send {} for all retained records. Query parameters are not accepted. "
            "Dates are inclusive in the application timezone. "
            "Every response includes monthly postulation cohorts and monthly recorded activity. "
            "Dates independently filter request creation for cohort metrics and event dates for activity metrics. "
            "series.cohort and series.activity contain only populated months, labelled with the first day "
            "of each month; a label can precede date_from when the range starts mid-month. "
            "Summary, distributions, aging, criteria and timings describe the creation cohort and its current "
            "results, including decisions after date_to. Activity counts events within the selected dates, "
            "regardless of request creation date. Current snapshot is module-wide and ignores all filters. "
            "Approved denotes recorded approval, not verified execution; dates do not identify formal cycles. "
            "All six filters are optional; omit unused fields rather than sending null or empty strings. "
            "Invalid filters, unknown fields (including removed date_basis and group_by), reversed date ranges, "
            "non-object payloads and query parameters return HTTP 400. Non-JSON bodies return HTTP 415. "
            "Empty selections return zero counts, empty series and null timing statistics. "
            "Authentication and the global Metrics_Panel_Admin permission (or superuser) are required."
        ),
    )
    def post(self, request):
        if request.query_params:
            return http_response.bad_request(message="Send metrics filters in the JSON body, not query parameters.")
        if not isinstance(request.data, dict):
            return http_response.bad_request(message="Metrics filters must be a JSON object.")
        serializer = HCParticipationMetricsFilterSerializer(data=request.data)
        unsupported = set(request.data) - set(serializer.fields)
        if unsupported:
            return http_response.bad_request(
                message="Unsupported metrics filters.",
                data={"unsupported": sorted(unsupported)},
            )
        if not serializer.is_valid():
            return http_response.bad_request(message="Invalid metrics filters.", data=serializer.errors)
        return http_response.ok(
            message="HC participation metrics.",
            data=get_hc_participation_metrics(serializer.validated_data),
        )


class RunHCEvaluationAPIView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(request=None, responses={status.HTTP_200_OK: dict})
    def post(self, request):
        if not request.user.is_superuser and not request.user.is_staff:
            return http_response.custom_response(
                code=status.HTTP_403_FORBIDDEN,
                status="forbidden",
                message="Only staff or superuser can run HC evaluation.",
                data={},
            )

        try:
            result = run_hc_participation_evaluation(user=request.user)
            return http_response.ok(
                message="HC evaluation executed successfully.",
                data=result,
            )
        except Exception as exc:
            logger.exception("HC evaluation API execution failed: %s", exc)
            return http_response.error(
                message=f"HC evaluation failed: {str(exc)}",
                data={},
            )


class DeleteHCParticipationRecordsAPIView(APIView):
    permission_classes = (IsAuthenticated,)
    serializer_class = DeleteHCParticipationRecordsRequestSerializer

    @extend_schema(
        request=DeleteHCParticipationRecordsRequestSerializer,
        responses={status.HTTP_200_OK: dict},
    )
    def post(self, request):
        if not request.user.is_superuser and not request.user.is_staff:
            return http_response.custom_response(
                code=status.HTTP_403_FORBIDDEN,
                status="forbidden",
                message="Only staff or superuser can delete HC participation records.",
                data={},
            )

        serializer = DeleteHCParticipationRecordsRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return http_response.bad_request(
                message="'start_date' and 'end_date' must be valid dates in YYYY-MM-DD format.",
                data=serializer.errors,
            )

        start_date = serializer.validated_data["start_date"]
        end_date = serializer.validated_data["end_date"]

        try:
            result = delete_hc_participation_records_by_date_range(start_date, end_date)
            return http_response.ok(
                message="HC participation records deleted successfully.",
                data=result,
            )
        except ValueError as exc:
            return http_response.bad_request(message=str(exc), data={})
        except Exception as exc:
            logger.exception("HC participation records deletion failed: %s", exc)
            return http_response.error(
                message=f"HC participation records deletion failed: {str(exc)}",
                data={},
            )


class FinalizePendingHCParticipationRequestsAPIView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(request=None, responses={status.HTTP_200_OK: dict})
    def post(self, request):
        if not request.user.is_superuser and not request.user.is_staff:
            return http_response.custom_response(
                code=status.HTTP_403_FORBIDDEN,
                status="forbidden",
                message="Only staff or superuser can finalize pending HC participation requests.",
                data={},
            )

        try:
            result = finalize_pending_hc_participation_requests(request.user)
            return http_response.ok(
                message="Pending HC participation requests finalized successfully.",
                data=result,
            )
        except Exception as exc:
            logger.exception("Finalizing pending HC participation requests failed: %s", exc)
            return http_response.error(
                message=f"Finalizing pending HC participation requests failed: {str(exc)}",
                data={},
            )


class ReturnHCParticipationToPendingAPIView(APIView):
    permission_classes = (IsAuthenticated,)
    serializer_class = ReturnHCParticipationToPendingRequestSerializer

    @extend_schema(
        request=ReturnHCParticipationToPendingRequestSerializer,
        responses={status.HTTP_200_OK: dict},
    )
    def post(self, request, hc_id):
        operative_user = (getattr(settings, "OPERATIVE_USER", "") or "").strip()
        is_operative = bool(operative_user) and request.user.username == operative_user
        if not request.user.is_superuser and not is_operative:
            return http_response.custom_response(
                code=status.HTTP_403_FORBIDDEN,
                status="forbidden",
                message="Only superuser or OPERATIVE_USER can return HC requests to Pending.",
                data={},
            )

        serializer = ReturnHCParticipationToPendingRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return http_response.bad_request(
                message="Invalid request payload.",
                data=serializer.errors,
            )

        hc_request = get_object_or_404(HCParticipation, pk=hc_id)
        reason = serializer.validated_data.get("reason", "")

        try:
            updated_request = return_hc_participation_to_pending(hc_request, request.user, reason=reason)
            return http_response.ok(
                message="SDT participation request returned to Pending successfully.",
                data={
                    "hc_id": str(updated_request.uuid),
                    "status": updated_request.status,
                    "final_status": updated_request.final_status,
                },
            )
        except InvalidHCParticipationTransition as exc:
            return http_response.bad_request(message=str(exc), data={})
        except Exception as exc:
            logger.exception("Return HC request to pending failed: %s", exc)
            return http_response.error(
                message=f"Return HC request to pending failed: {str(exc)}",
                data={},
            )

