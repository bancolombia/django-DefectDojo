from rest_framework import serializers
from dojo.api_v2.serializers import NoteSerializer, FindingSerializer
from dojo.models import Risk_Acceptance, Notes, Dojo_User, Finding, Engagement
from drf_spectacular.utils import extend_schema_field
from django.urls import reverse


class RiskAcceptanceToNotesSerializer(serializers.Serializer):
    risk_acceptance = serializers.PrimaryKeyRelatedField(
        queryset=Risk_Acceptance.objects.all(), many=False, allow_null=True,
    )
    notes = NoteSerializer(many=True)


class RiskAcceptanceFindingActionSerializer(serializers.Serializer):
    EVENT_ACCEPT = "accept"
    EVENT_ACCEPT_LEGACY = "accepte"
    EVENT_REJECT = "reject"
    EVENT_DELETE = "delete"

    EVENT_CHOICES = (
        (EVENT_ACCEPT, EVENT_ACCEPT),
        (EVENT_ACCEPT_LEGACY, EVENT_ACCEPT_LEGACY),
        (EVENT_REJECT, EVENT_REJECT),
        (EVENT_DELETE, EVENT_DELETE),
    )

    event = serializers.ChoiceField(choices=EVENT_CHOICES)
    finding = serializers.PrimaryKeyRelatedField(queryset=Finding.objects.all())