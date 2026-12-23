from rest_framework import serializers

from dojo.engine_participation.models import HCParticipation


class HCParticipationMetricsFilterSerializer(serializers.Serializer):
    date_from = serializers.DateField(
        required=False,
        help_text=(
            "Inclusive start date (YYYY-MM-DD) in the application timezone. "
            "Independently filters creation dates for cohorts and event dates for activity. "
            "Omit for no lower bound."
        ),
    )
    date_to = serializers.DateField(
        required=False,
        help_text=(
            "Inclusive end date (YYYY-MM-DD) in the application timezone; must be on or after date_from. "
            "Independently filters creation dates for cohorts and event dates for activity. "
            "Omit for no upper bound."
        ),
    )
    recommendation = serializers.ChoiceField(
        choices=HCParticipation.RECOMMENDATION_CHOICES,
        required=False,
        help_text="Recommendation recorded at evaluation. Omit to include all recommendations.",
    )
    status = serializers.ChoiceField(
        choices=HCParticipation.STATUS_CHOICES,
        required=False,
        help_text="Current request status for both postulation and activity metrics.",
    )
    business_criticality = serializers.ChoiceField(
        choices=HCParticipation.BUSSINESS_CRITICALITY_CHOICES,
        required=False,
        help_text="Business criticality recorded at evaluation. Omit to include all criticalities.",
    )
    product_type = serializers.IntegerField(min_value=1, required=False, help_text="Current product type ID.")

    def validate(self, attrs):
        if attrs.get("date_from") and attrs.get("date_to") and attrs["date_from"] > attrs["date_to"]:
            raise serializers.ValidationError({"date_to": "Must be on or after date_from."})
        return attrs


class HCParticipationMetricsSeriesSerializer(serializers.Serializer):
    cohort = serializers.ListField(
        child=serializers.DictField(),
        help_text="Monthly request counts by creation date, including their current results.",
    )
    activity = serializers.ListField(
        child=serializers.DictField(),
        help_text="Monthly transition counts by event date, regardless of request creation date.",
    )


class HCParticipationMetricsDataSerializer(serializers.Serializer):
    metadata = serializers.DictField()
    summary = serializers.DictField(
        child=serializers.IntegerField(),
        help_text="Current results of requests created in the selected dates, including later decisions.",
    )
    activity = serializers.DictField(
        child=serializers.IntegerField(),
        help_text=(
            "Status transitions recorded in the selected dates, even for requests created earlier. "
            "Includes event counts and distinct request/product counts; repeated transitions count separately."
        ),
    )
    distributions = serializers.DictField(
        child=serializers.ListField(child=serializers.DictField()),
        help_text="Current recommendation, status, criticality and product type distributions of the creation cohort.",
    )
    series = HCParticipationMetricsSeriesSerializer()
    timings = serializers.DictField(
        help_text=(
            "Ingress/removal creation-to-review and review-to-approval samples, median_days and p90_days. "
            "Uses all recorded transitions of the creation cohort, including decisions after date_to. "
            "Rejections/reopenings invalidate review-to-approval pairs. Missing statistics are null."
        ),
    )
    aging = serializers.DictField(
        child=serializers.DictField(child=serializers.IntegerField()),
        help_text=(
            "Current Pending/Reviewed creation-cohort requests aged since creation: "
            "up to 7, over 7 to 15, over 15 to 30, and over 30 days."
        ),
    )
    criteria = serializers.DictField(
        child=serializers.ListField(child=serializers.DictField()),
        help_text="Retained manual-postulation and ingress-confirmation criteria frequencies in the creation cohort.",
    )
    current_snapshot = serializers.DictField(
        help_text="Global current execution and quota snapshot, independent of all filters; not historical capacity.",
    )


class HCParticipationMetricsResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    code = serializers.IntegerField()
    message = serializers.CharField()
    data = HCParticipationMetricsDataSerializer()


class DeleteHCParticipationRecordsRequestSerializer(serializers.Serializer):
    start_date = serializers.DateField(
        required=True,
        help_text="Start of the date range (inclusive), format YYYY-MM-DD.",
    )
    end_date = serializers.DateField(
        required=True,
        help_text="End of the date range (inclusive), format YYYY-MM-DD.",
    )


class ReturnHCParticipationToPendingRequestSerializer(serializers.Serializer):
    reason = serializers.CharField(
        required=False,
        allow_blank=True,
        help_text="Optional reason for returning the request to Pending.",
    )
