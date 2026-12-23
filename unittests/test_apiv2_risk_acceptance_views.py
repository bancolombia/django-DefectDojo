from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient, APITestCase
from unittest.mock import patch

from dojo.models import Dojo_User, Finding, Note_Type, Notes, Risk_Acceptance


class RiskAcceptanceViewSetTests(APITestCase):
    fixtures = ["dojo_testdata.json"]

    def setUp(self):
        token = Token.objects.get(user__username="admin")
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Token " + token.key)
        self.admin = Dojo_User.objects.get(username="admin")
        self.risk_acceptance = Risk_Acceptance.objects.order_by("id").first()
        self.assertIsNotNone(self.risk_acceptance)

    def test_notes_get_returns_current_notes(self):
        note = Notes.objects.create(
            entry="existing note",
            author=self.admin,
            private=False,
        )
        self.risk_acceptance.notes.add(note)

        url = reverse("risk_acceptance-notes", kwargs={"pk": self.risk_acceptance.id})
        response = self.client.get(url, format="json")

        self.assertEqual(status.HTTP_200_OK, response.status_code, response.data)
        self.assertEqual(self.risk_acceptance.id, response.data["risk_acceptance"])
        self.assertIn(note.id, [entry["id"] for entry in response.data["notes"]])

    def test_notes_post_creates_and_links_note(self):
        url = reverse("risk_acceptance-notes", kwargs={"pk": self.risk_acceptance.id})
        payload = {
            "entry": "new api note",
            "private": True,
        }

        response = self.client.post(url, payload, format="json")

        self.assertEqual(status.HTTP_201_CREATED, response.status_code, response.data)
        created_note = self.risk_acceptance.notes.filter(entry="new api note").first()
        self.assertIsNotNone(created_note)
        self.assertTrue(created_note.private)
        self.assertEqual(self.admin.id, created_note.author_id)

    def test_notes_post_rejects_duplicate_single_note_type(self):
        note_type = Note_Type.objects.create(
            name="single-note-type-ra",
            description="single type for risk acceptance test",
            is_single=True,
        )
        note = Notes.objects.create(
            entry="existing single note",
            author=self.admin,
            private=False,
            note_type=note_type,
        )
        self.risk_acceptance.notes.add(note)

        url = reverse("risk_acceptance-notes", kwargs={"pk": self.risk_acceptance.id})
        payload = {
            "entry": "duplicate single note",
            "private": False,
            "note_type": note_type.id,
        }
        response = self.client.post(url, payload, format="json")

        self.assertEqual(status.HTTP_400_BAD_REQUEST, response.status_code)
        self.assertIn("Only one instance of this note_type", str(response.data))

    def test_upload_file_without_file_returns_bad_request(self):
        url = reverse("risk_acceptance-upload-file", kwargs={"pk": self.risk_acceptance.id})

        response = self.client.post(url, {}, format="multipart")

        self.assertEqual(status.HTTP_400_BAD_REQUEST, response.status_code)

    def test_download_proof_without_file_returns_not_found(self):
        self.risk_acceptance.path = None
        self.risk_acceptance.save(update_fields=["path"])
        url = reverse("risk_acceptance-download-proof", kwargs={"pk": self.risk_acceptance.id})

        response = self.client.get(url, format="json")

        self.assertEqual(status.HTTP_404_NOT_FOUND, response.status_code)

    def test_finding_action_invalid_payload_returns_bad_request(self):
        url = reverse("risk_acceptance-finding-action", kwargs={"pk": self.risk_acceptance.id})
        response = self.client.post(url, {"event": "accept"}, format="json")
        self.assertEqual(status.HTTP_400_BAD_REQUEST, response.status_code, response.data)

    @patch("dojo.api_v2.risk_acceptance.views.UseCaseRiskAcceptanceFindingAction.execute")
    def test_finding_action_returns_service_response(self, mock_execute):
        finding = Finding.objects.order_by("id").first()
        self.assertIsNotNone(finding)
        mock_execute.return_value = {
            "event": "accept",
            "finding_id": finding.id,
            "risk_acceptance_id": self.risk_acceptance.id,
            "message": "ok",
        }

        url = reverse("risk_acceptance-finding-action", kwargs={"pk": self.risk_acceptance.id})
        response = self.client.post(
            url,
            {"event": "accept", "finding": finding.id},
            format="json",
        )

        self.assertEqual(status.HTTP_200_OK, response.status_code, response.data)
        self.assertEqual("ok", response.data["message"])
