from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient, APITestCase

from dojo.models import Announcement


class AnnouncementViewSetTests(APITestCase):
    fixtures = ["dojo_testdata.json"]

    def setUp(self):
        token = Token.objects.get(user__username="admin")
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Token " + token.key)
        self.list_url = reverse("announcement-list")
        Announcement.objects.all().delete()

    def test_list_returns_announcements_ordered_by_id(self):
        Announcement.objects.create(id=20, message="late", style="info", dismissable=False)
        Announcement.objects.create(id=10, message="early", style="warning", dismissable=True)

        response = self.client.get(self.list_url, format="json")

        self.assertEqual(status.HTTP_200_OK, response.status_code, response.data)
        payload = response.data["results"] if isinstance(response.data, dict) and "results" in response.data else response.data
        self.assertEqual([10, 20], [item["id"] for item in payload])

    def test_create_allows_single_announcement(self):
        payload = {
            "message": "System maintenance",
            "style": "warning",
            "dismissable": True,
        }

        response = self.client.post(self.list_url, payload, format="json")

        self.assertEqual(status.HTTP_201_CREATED, response.status_code, response.data)
        self.assertEqual(1, Announcement.objects.count())
        self.assertEqual("System maintenance", Announcement.objects.get(id=1).message)

    def test_create_second_announcement_returns_validation_error(self):
        Announcement.objects.create(id=1, message="existing", style="info", dismissable=False)
        payload = {
            "message": "second",
            "style": "danger",
            "dismissable": False,
        }

        response = self.client.post(self.list_url, payload, format="json")

        self.assertEqual(status.HTTP_400_BAD_REQUEST, response.status_code, response.data)
        self.assertIn("No more than one Announcement is allowed", str(response.data))

    def test_patch_updates_existing_announcement(self):
        announcement = Announcement.objects.create(
            id=1,
            message="before",
            style="info",
            dismissable=False,
        )
        detail_url = reverse("announcement-detail", kwargs={"pk": announcement.id})

        response = self.client.patch(detail_url, {"message": "after"}, format="json")

        self.assertEqual(status.HTTP_200_OK, response.status_code, response.data)
        announcement.refresh_from_db()
        self.assertEqual("after", announcement.message)

    def test_delete_removes_existing_announcement(self):
        announcement = Announcement.objects.create(
            id=1,
            message="to delete",
            style="success",
            dismissable=True,
        )
        detail_url = reverse("announcement-detail", kwargs={"pk": announcement.id})

        response = self.client.delete(detail_url, format="json")

        self.assertEqual(status.HTTP_204_NO_CONTENT, response.status_code, response.data)
        self.assertFalse(Announcement.objects.filter(id=announcement.id).exists())
