from rest_framework import serializers

from dojo.models import Engagement


class MetricsIARecommendationSerializers(serializers.Serializer):
    CHOICES_FIELD_EXCLUDE = [("findings", "findings"),]
    start_date = serializers.DateField(required=False, allow_null=True)
    end_date = serializers.DateField(required=False, allow_null=True)
    username = serializers.CharField(required=False, allow_null=True)
    exclude_field = serializers.ChoiceField(
            choices=CHOICES_FIELD_EXCLUDE,
            required=False,
            allow_null=True,
            error_messages={
                    "invalid_choice": "Invalid choice.Available options are: [findings]."
            }
    )


class FindingTypeMetricsFilterSerializer(serializers.Serializer):
    product_type_id = serializers.IntegerField(min_value=1, required=False)
    product_id = serializers.IntegerField(min_value=1, required=False)
    engagement_id = serializers.IntegerField(min_value=1, required=False)
    start_date = serializers.DateField(
        required=False,
        help_text="First discovery date, inclusive.",
    )
    end_date = serializers.DateField(
        required=False,
        help_text="Last discovery date, inclusive.",
    )

    def validate(self, attrs):
        start_date = attrs.get("start_date")
        end_date = attrs.get("end_date")
        if start_date and end_date and start_date > end_date:
            raise serializers.ValidationError(
                {"end_date": "Must be on or after start_date."},
            )
        return attrs


class FindingTypeSeveritySerializer(serializers.Serializer):
    critical = serializers.IntegerField()
    high = serializers.IntegerField()
    medium = serializers.IntegerField()
    low = serializers.IntegerField()
    info = serializers.IntegerField()
    unknown = serializers.IntegerField()


class FindingTypeMetricsRowSerializer(serializers.Serializer):
    type = serializers.CharField()
    findings = serializers.IntegerField()
    percentage = serializers.FloatField()
    severity = FindingTypeSeveritySerializer()


class FindingTypeMetricsSerializer(serializers.Serializer):
    total_findings = serializers.IntegerField()
    classified_findings = serializers.IntegerField()
    unclassified_findings = serializers.IntegerField()
    generated_at = serializers.DateTimeField()
    filters = FindingTypeMetricsFilterSerializer()
    results = FindingTypeMetricsRowSerializer(many=True)


class MetricsDevicesWithoutFindingsFilterSerializer(serializers.Serializer):
    PROVIDER_CHOICES = (
        ("TENABLE", "TENABLE"),
        ("SERVERLESS", "SERVERLESS"),
        ("IMAGES", "IMAGES"),
    )

    provider = serializers.ChoiceField(
        choices=PROVIDER_CHOICES,
        required=False,
    )


class MetricsDevicesWithoutFindingsSerializer(serializers.ModelSerializer):
    idEngagement = serializers.IntegerField(source="id", read_only=True)

    class Meta:
        model = Engagement
        fields = (
            "idEngagement",
            "name",
            "product_name",
            "product_type_name",
            "provider",
            "class_id",
            "item_class_id",
        )
