from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from PIL import Image
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient, APITestCase

from dojo.finding.helper import get_reviewers_for_finding
from dojo.models import Finding, Notes
from dojo.utils import validate_type_file


class PeerReviewTestCase(APITestCase):

    fixtures = ["dojo_testdata.json"]

    def setUp(self):
        token = Token.objects.get(user__username="admin")

        self.client = APIClient()
        self.client.credentials(
            HTTP_AUTHORIZATION="Token " + token.key
        )

        self.finding = Finding.objects.first()
        self.finding.under_review = True
        self.finding.save(update_fields=["under_review"])

        self.url = reverse("peer_review-list")

    def test_list_peer_reviews(self):
        response = self.client.get(self.url)

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

        finding_ids = [
            item["finding_id"]
            for item in response.data["results"]
        ]

        self.assertIn(self.finding.pk, finding_ids)

    def test_retrieve_peer_review(self):
        url = reverse(
            "peer_review-detail",
            kwargs={"pk": self.finding.pk},
        )

        response = self.client.get(url)

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

        self.assertEqual(
            response.data["finding_id"],
            self.finding.pk,
        )

        self.assertTrue(response.data["under_review"])

    def test_peer_review_pagination(self):
        response = self.client.get(
            self.url,
            {"limit": 1, "offset": 0},
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

        self.assertEqual(
            len(response.data["results"]),
            1,
        )

        self.assertGreaterEqual(
            response.data["count"],
            1,
        )

    def get_assignment_url(self):
        return reverse(
            "peer_review-assign-reviewer",
            kwargs={"pk": self.finding.pk},
        )

    def get_valid_reviewer(self):
        users, _, _ = get_reviewers_for_finding(
            self.finding
        )

        reviewer = users.filter(
            is_active=True
        ).exclude(
            pk=self.finding.review_requested_by_id
        ).exclude(
            username="admin"
        ).exclude(
            pk__in=self.finding.reviewers.values_list(
                "pk", flat=True
            )
        ).first()

        self.assertIsNotNone(
            reviewer,
            "No eligible reviewer found in fixtures",
        )

        return reviewer

    def test_assign_reviewer(self):
        reviewer = self.get_valid_reviewer()

        previous_reviewers = sorted(
            self.finding.reviewers.values_list(
                "pk", flat=True
            )
        )

        reason = "Peer review assignment test"

        response = self.client.patch(
            self.get_assignment_url(),
            {
                "reviewers": [reviewer.pk],
                "reason": reason,
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

        self.finding.refresh_from_db()

        self.assertEqual(
            list(
                self.finding.reviewers.values_list(
                    "pk", flat=True
                )
            ),
            [reviewer.pk],
        )

        self.assertEqual(
            response.data["previous_reviewers"],
            previous_reviewers,
        )

        self.assertEqual(
            response.data["new_reviewers"],
            [reviewer.pk],
        )

        self.assertEqual(
            response.data["reason"],
            reason,
        )

        self.assertTrue(
            self.finding.notes.filter(
                entry__contains=reason,
                private=True,
                author__username="admin",
            ).exists()
        )

    def test_assign_reviewer_without_reason(self):
        reviewer = self.get_valid_reviewer()

        previous_reviewers = list(
            self.finding.reviewers.values_list(
                "pk", flat=True
            )
        )

        previous_notes = self.finding.notes.count()

        response = self.client.patch(
            self.get_assignment_url(),
            {
                "reviewers": [reviewer.pk],
                "reason": "",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.finding.refresh_from_db()

        self.assertCountEqual(
            self.finding.reviewers.values_list(
                "pk", flat=True
            ),
            previous_reviewers,
        )

        self.assertEqual(
            self.finding.notes.count(),
            previous_notes,
        )

    def test_assign_empty_reviewers(self):
        response = self.client.patch(
            self.get_assignment_url(),
            {
                "reviewers": [],
                "reason": "Assignment test",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_create_peer_review_comment(self):
        url = reverse(
            "peer_review-comments",
            kwargs={"pk": self.finding.pk},
        )

        entry = "Peer review comment test"

        response = self.client.post(
            url,
            {"entry": entry},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
        )

        note = Notes.objects.get(
            pk=response.data["id"]
        )

        self.assertEqual(note.entry, entry)

        self.assertEqual(
            note.author.username,
            "admin",
        )

        self.assertTrue(note.private)

        self.assertTrue(
            self.finding.notes.filter(
                pk=note.pk
            ).exists()
        )

    def test_create_empty_comment(self):
        url = reverse(
            "peer_review-comments",
            kwargs={"pk": self.finding.pk},
        )

        previous_notes = self.finding.notes.count()

        response = self.client.post(
            url,
            {"entry": ""},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.assertEqual(
            self.finding.notes.count(),
            previous_notes,
        )

    def test_upload_peer_review_evidence(self):
        url = reverse(
            "peer_review-evidence",
            kwargs={"pk": self.finding.pk},
        )

        content = b'{"result": "ok"}'

        evidence = SimpleUploadedFile(
            "evidence.json",
            content,
            content_type="application/json",
        )

        with TemporaryDirectory() as directory:
            with override_settings(
                MEDIA_ROOT=directory
            ):
                response = self.client.post(
                    url,
                    {
                        "files": [evidence],
                        "description": "Evidence test",
                    },
                    format="multipart",
                )

                self.assertEqual(
                    response.status_code,
                    status.HTTP_201_CREATED,
                )

                self.assertEqual(
                    len(response.data["files"]),
                    1,
                )

                file_id = response.data["files"][0]["id"]

                uploaded_file = self.finding.files.get(
                    pk=file_id
                )

                with uploaded_file.file.open("rb") as file:
                    self.assertEqual(
                        file.read(),
                        content,
                    )

    def test_upload_empty_evidence(self):
        url = reverse(
            "peer_review-evidence",
            kwargs={"pk": self.finding.pk},
        )

        previous_files = self.finding.files.count()

        evidence = SimpleUploadedFile(
            "empty.json",
            b"",
            content_type="application/json",
        )

        response = self.client.post(
            url,
            {"files": [evidence]},
            format="multipart",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.assertEqual(
            self.finding.files.count(),
            previous_files,
        )

    def test_assign_inactive_reviewer(self):
        reviewer = get_user_model().objects.create_user(
            username="inactive_test_reviewer",
            is_active=False,
        )

        previous_reviewers = list(
            self.finding.reviewers.values_list(
                "pk", flat=True
            )
        )

        response = self.client.patch(
            self.get_assignment_url(),
            {
                "reviewers": [reviewer.pk],
                "reason": "Inactive reviewer test",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.assertCountEqual(
            self.finding.reviewers.values_list(
                "pk", flat=True
            ),
            previous_reviewers,
        )

    def test_upload_multiple_evidences(self):
        url = reverse(
            "peer_review-evidence",
            kwargs={"pk": self.finding.pk},
        )

        files = [
            SimpleUploadedFile(
                "first.json",
                b'{"result": 1}',
                content_type="application/json",
            ),
            SimpleUploadedFile(
                "second.json",
                b'{"result": 2}',
                content_type="application/json",
            ),
        ]

        previous_count = self.finding.files.count()

        with TemporaryDirectory() as directory:
            with override_settings(
                MEDIA_ROOT=directory
            ):
                response = self.client.post(
                    url,
                    {"files": files},
                    format="multipart",
                )

                self.assertEqual(
                    response.status_code,
                    status.HTTP_201_CREATED,
                )

                self.assertEqual(
                    len(response.data["files"]),
                    2,
                )

                self.assertEqual(
                    self.finding.files.count(),
                    previous_count + 2,
                )

    def test_upload_invalid_json(self):
        url = reverse(
            "peer_review-evidence",
            kwargs={"pk": self.finding.pk},
        )

        evidence = SimpleUploadedFile(
            "invalid.json",
            b"This is not valid JSON",
            content_type="application/json",
        )

        previous_count = self.finding.files.count()

        with TemporaryDirectory() as directory:
            with override_settings(
                MEDIA_ROOT=directory
            ):
                response = self.client.post(
                    url,
                    {"files": [evidence]},
                    format="multipart",
                )

                self.assertEqual(
                    response.status_code,
                    status.HTTP_400_BAD_REQUEST,
                )

                self.assertEqual(
                    self.finding.files.count(),
                    previous_count,
                )

    def test_inactive_peer_review_not_listed(self):
        self.finding.under_review = False
        self.finding.save(update_fields=["under_review"])

        response = self.client.get(self.url)

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

        finding_ids = [
            item["finding_id"]
            for item in response.data["results"]
        ]

        self.assertNotIn(
            self.finding.pk,
            finding_ids,
        )

    def test_retrieve_inactive_peer_review(self):
        self.finding.under_review = False
        self.finding.save(update_fields=["under_review"])

        url = reverse(
            "peer_review-detail",
            kwargs={"pk": self.finding.pk},
        )

        response = self.client.get(url)

        self.assertEqual(
            response.status_code,
            status.HTTP_404_NOT_FOUND,
        )

class PeerReviewFileValidationTestCase(SimpleTestCase):

    def test_validate_valid_png(self):
        buffer = BytesIO()

        Image.new("RGB", (10, 10)).save(
            buffer,
            format="PNG",
        )

        file = SimpleUploadedFile(
            "image.png",
            buffer.getvalue(),
            content_type="image/png",
        )

        result = validate_type_file(
            file,
            [".jpg", ".png", ".pdf"],
        )

        self.assertIs(result, file)
        self.assertEqual(file.tell(), 0)

    def test_validate_valid_json(self):
        file = SimpleUploadedFile(
            "evidence.json",
            b'{"result": "ok"}',
            content_type="application/json",
        )

        result = validate_type_file(
            file,
            [".json"],
        )

        self.assertIs(result, file)
        self.assertEqual(file.tell(), 0)

    def test_validate_json_not_allowed(self):
        file = SimpleUploadedFile(
            "evidence.json",
            b'{"result": "ok"}',
            content_type="application/json",
        )

        with self.assertRaises(ValidationError):
            validate_type_file(
                file,
                [".jpg", ".png", ".pdf"],
            )

    def test_validate_file_size_limit(self):
        file = SimpleUploadedFile(
            "large.json",
            b"x" * (10 * 1024 * 1024 + 1),
            content_type="application/json",
        )

        with self.assertRaises(ValidationError):
            validate_type_file(
                file,
                [".json"],
            )
