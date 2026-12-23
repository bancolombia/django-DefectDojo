from datetime import date, datetime

from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient, APITestCase

from dojo.api_v2.metrics.helper import apply_filter
from dojo.models import Finding, Product_Member, Role, Test, Test_Type, User
from dojo.tools.twistlock.parser import TwistlockCSVParser, get_item


class MetricIARecommendationApiViewTestCase(APITestCase):
    fixtures = ["dojo_testdata.json"]

    def setUp(self):
        token = Token.objects.get(user__username="admin")
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Token " + token.key)
        self.url = reverse('metrics_ia_recommendation')

        self.user = User.objects.get(username="admin")
        findings = Finding.objects.all()
        self.finding1 = findings[0]
        self.finding2 = findings[1]
        self.data_ia_recommendation = {
            "data": {
                "last_modified": "2025-06-04",
                "user": "admin",
                "like_status": True,
                "mitigations": [
                    "mitigation Test"
                ],
                "files_to_fix": [
                    "Dockerfile"
                ],
                "recommendations": [
                    "recommendation Test"
                ]
            },
            "status": "Success"
        }

    def test_get_metrics_ia_recommendation_success(self):
        """Test successful retrieval of IA recommendation metrics"""
        self.finding1.ia_recommendation = self.data_ia_recommendation
        self.finding1.save()
        response = self.client.get(self.url,
                                   self.data_ia_recommendation,
                                   format='json')
        self.assertEqual(response.status_code,
                         status.HTTP_200_OK,
                         response.data)
        self.assertIn("interaction_counter", response.data["results"])
        self.assertIn("like_counter", response.data["results"])
        self.assertIn("dislike_counter", response.data["results"])
        self.assertIn("users", response.data["results"])
        # like general
        self.assertEqual(1, response.data["results"]["interaction_counter"])
        self.assertEqual(1, response.data["results"]["like_counter"])
        self.assertEqual(0, response.data["results"]["dislike_counter"])
        # like for user
        self.assertEqual(1, response.data["results"]["users"][0]["interaction_counter"])
        self.assertEqual(1, response.data["results"]["users"][0]["like_counter"])
        self.assertEqual(0, response.data["results"]["users"][0]["dislike_counter"])

    def test_get_metrics_ia_recommendation_dislikes(self):
        self.finding1.ia_recommendation = self.data_ia_recommendation
        self.finding1.ia_recommendation["data"]["like_status"] = False
        self.finding1.save()
        response = self.client.get(self.url,
                                   self.data_ia_recommendation,
                                   format='json')
        self.assertEqual(response.status_code,
                         status.HTTP_200_OK,
                         response.data)
        self.assertIn("interaction_counter", response.data["results"])
        self.assertIn("like_counter", response.data["results"])
        self.assertIn("dislike_counter", response.data["results"])
        self.assertIn("users", response.data["results"])
        # like general
        self.assertEqual(1, response.data["results"]["interaction_counter"])
        self.assertEqual(0, response.data["results"]["like_counter"])
        self.assertEqual(1, response.data["results"]["dislike_counter"])
        # like for user
        self.assertEqual(1, response.data["results"]["users"][0]["interaction_counter"])
        self.assertEqual(1, response.data["results"]["users"][0]["dislike_counter"])
        self.assertEqual(0, response.data["results"]["users"][0]["like_counter"])

    def test_get_metrics_ia_recommendation_like_and_dislike(self):
        self.finding1.ia_recommendation = self.data_ia_recommendation
        self.finding1.ia_recommendation["data"]["like_status"] = True
        self.finding1.save()
        self.finding2.ia_recommendation = self.data_ia_recommendation
        self.finding2.ia_recommendation["data"]["like_status"] = False
        self.finding2.save()
        response = self.client.get(self.url,
                                   self.data_ia_recommendation,
                                   format='json')
        self.assertEqual(response.status_code,
                         status.HTTP_200_OK,
                         response.data)
        self.assertIn("interaction_counter", response.data["results"])
        self.assertIn("like_counter", response.data["results"])
        self.assertIn("dislike_counter", response.data["results"])
        self.assertIn("users", response.data["results"])
        # like general
        self.assertEqual(2, response.data["results"]["interaction_counter"])
        self.assertEqual(1, response.data["results"]["like_counter"])
        self.assertEqual(1, response.data["results"]["dislike_counter"])
        # like for user
        self.assertEqual(2, response.data["results"]["users"][0]["interaction_counter"])
        self.assertEqual(1, response.data["results"]["users"][0]["like_counter"])
        self.assertEqual(1, response.data["results"]["users"][0]["dislike_counter"])

    def test_apply_filter_within_date_range(self):
        self.finding1.ia_recommendation = self.data_ia_recommendation
        self.finding1.ia_recommendation["data"]["last_modified"] = "2025-05-15"
        self.finding1.save()
        """Test filtering when the date is within the range"""
        start_date = datetime.strptime("2025-05-01", "%Y-%m-%d").date()
        end_date = datetime.strptime("2025-06-30", "%Y-%m-%d").date()
        result = apply_filter(self.finding1,
                              start_date=start_date,
                              end_date=end_date)
        self.assertTrue(result)

    def test_apply_filter_outside_date_range(self):
        """Test filtering when the date is outside the range"""
        self.finding1.ia_recommendation = self.data_ia_recommendation
        self.finding1.ia_recommendation["data"]["last_modified"] = "2025-05-15"
        self.finding1.save()
        start_date = datetime.strptime("2025-07-01", "%Y-%m-%d").date()
        end_date = datetime.strptime("2025-07-30", "%Y-%m-%d").date()
        result = apply_filter(self.finding1, start_date=start_date, end_date=end_date)
        self.assertFalse(result)

    def test_apply_filter_only_start_date(self):
        """Test filtering with only a start date"""
        self.finding1.ia_recommendation = self.data_ia_recommendation
        self.finding1.ia_recommendation["data"]["last_modified"] = "2025-05-15"
        self.finding1.save()
        start_date = datetime.strptime("2025-05-01", "%Y-%m-%d").date()
        result = apply_filter(self.finding1, start_date=start_date)
        self.assertTrue(result)

    def test_apply_filter_only_end_date(self):
        """Test filtering with only an end date"""
        self.finding1.ia_recommendation = self.data_ia_recommendation
        self.finding1.ia_recommendation["data"]["last_modified"] = "2025-05-15"
        self.finding1.save()
        end_date = datetime.strptime("2025-05-30", "%Y-%m-%d").date()
        result = apply_filter(self.finding1, end_date=end_date)
        self.assertTrue(result)

    def test_apply_filter_no_dates(self):
        """Test filtering with no dates provided"""
        self.finding1.ia_recommendation = self.data_ia_recommendation
        self.finding1.ia_recommendation["data"]["last_modified"] = "2025-05-15"
        self.finding1.save()
        result = apply_filter(self.finding1)
        self.assertTrue(result)

    def test_apply_filter_invalid_date_format(self):
        """Test filtering with an invalid date format in the finding"""
        self.finding1.ia_recommendation = self.data_ia_recommendation
        self.finding1.ia_recommendation["data"]["last_modified"] = "2025-05-15"
        self.finding1.save()
        self.finding1.ia_recommendation["data"]["last_modified"] = "invalid-date"
        start_date = datetime.strptime("2025-05-01", "%Y-%m-%d").date()
        end_date = datetime.strptime("2025-06-30", "%Y-%m-%d").date()
        result = apply_filter(self.finding1, start_date=start_date, end_date=end_date)
        self.assertFalse(result)


class FindingTypeMetricsApiViewTestCase(APITestCase):
    fixtures = ["dojo_testdata.json"]

    def setUp(self):
        self.user = User.objects.get(username="admin")
        self.client.force_authenticate(self.user)
        self.url = reverse("metrics_findings_by_type")
        Finding.objects.update(active=False)
        self.test = Test.objects.select_related("engagement__product").first()
        self.other_test = Test.objects.exclude(
            engagement__product=self.test.engagement.product,
        ).first()
        twistlock, _ = Test_Type.objects.get_or_create(name="Twistlock Image Scan")
        other, _ = Test_Type.objects.get_or_create(name="Other Metrics Test Scanner")
        Test.objects.filter(pk=self.test.pk).update(test_type=twistlock)
        Test.objects.filter(pk=self.other_test.pk).update(test_type=other)

    def create_finding(self, description, severity, test=None, **kwargs):
        finding = Finding(
            test=test or self.test,
            title="Metric finding",
            description=description,
            severity=severity,
            numerical_severity="S0",
            reporter=self.user,
            **kwargs,
        )
        return Finding.objects.bulk_create([finding])[0]

    def test_counts_twistlock_csv_and_json_and_excludes_inactive_duplicates(self):
        csv_finding = TwistlockCSVParser().parse_issue({
            "CVE ID": "CVE-2025-0001",
            "Packages": "example",
            "Package Version": "1",
            "Severity": "critical",
            "Type": "OS",
        }, self.test)
        self.create_finding(csv_finding.description, "Critical")
        self.create_finding(csv_finding.description, "High")
        json_finding = get_item(
            {
                "id": "CVE-2025-0002",
                "packageName": "example",
                "packageVersion": "1",
                "severity": "medium",
            },
            self.test,
            [{"name": "example", "version": "1", "type": "java"}],
            "",
        )
        self.create_finding(json_finding.description, "Medium")
        self.create_finding("<p><strong>Type:</strong> None</p>", "Low")
        self.create_finding(csv_finding.description, "Other", test=self.other_test)
        self.create_finding(csv_finding.description, "Critical", duplicate=True)
        self.create_finding(csv_finding.description, "Critical", active=False)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["total_findings"], 5)
        self.assertEqual(response.data["classified_findings"], 3)
        self.assertEqual(response.data["unclassified_findings"], 2)
        rows = {row["type"]: row for row in response.data["results"]}
        self.assertEqual(rows["OS"]["findings"], 2)
        self.assertEqual(rows["OS"]["percentage"], 40.0)
        self.assertEqual(rows["OS"]["severity"]["critical"], 1)
        self.assertEqual(rows["OS"]["severity"]["high"], 1)
        self.assertEqual(rows["java"]["percentage"], 20.0)
        self.assertEqual(rows["java"]["severity"]["medium"], 1)
        self.assertEqual(rows["Sin Type"]["severity"]["low"], 1)
        self.assertEqual(rows["Sin Type"]["severity"]["unknown"], 1)

    def test_filters_and_invalid_input(self):
        self.create_finding("<p> Type: OS", "High", date=date(2026, 1, 1))
        self.create_finding("<p> Type: java", "Low", date=date(2026, 2, 1))
        self.create_finding("<p> Type: java", "Low", test=self.other_test)

        response = self.client.get(self.url, {"product_id": self.test.engagement.product_id})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["total_findings"], 2)
        self.assertEqual(response.data["results"][0]["percentage"], 50.0)
        self.assertEqual(response.data["filters"]["product_id"], self.test.engagement.product_id)

        response = self.client.get(self.url, {
            "start_date": "2026-01-01",
            "end_date": "2026-01-01",
        })
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["total_findings"], 1)
        self.assertEqual(response.data["results"][0]["type"], "OS")

        response = self.client.get(self.url, {
            "start_date": "2026-02-01",
            "end_date": "2026-01-01",
        })
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        response = self.client.get(self.url, {"limit": 1})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rounds_percentages_to_one_decimal_place(self):
        self.create_finding("<p> Type: OS", "High")
        self.create_finding("<p> Type: OS", "Low")
        self.create_finding("<p> Type: java", "Low")

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = {row["type"]: row for row in response.data["results"]}
        self.assertEqual(rows["OS"]["percentage"], 66.7)
        self.assertEqual(rows["java"]["percentage"], 33.3)

    def test_empty_and_product_scoped_permissions(self):
        self.create_finding("<p> Type: OS", "High")
        self.create_finding("<p> Type: java", "Low", test=self.other_test)
        user = User.objects.create_user(username="metrics-finding-reader")
        self.client.force_authenticate(user)

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["total_findings"], 0)
        self.assertEqual(response.data["results"], [])

        Product_Member.objects.create(
            user=user,
            product=self.test.engagement.product,
            role=Role.objects.get(name="Owner"),
        )
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["total_findings"], 1)
        self.assertEqual(response.data["results"][0]["type"], "OS")

    def test_requires_authentication(self):
        response = APIClient().get(self.url)
        self.assertIn(response.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_openapi_documents_filters_and_response(self):
        response = self.client.get(reverse("schema_oa3"), {"format": "json"})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        operation = response.data["paths"]["/api/v2/metrics/findings-by-type"]["get"]
        names = {parameter["name"] for parameter in operation["parameters"]}
        self.assertTrue({"product_id", "product_type_id", "engagement_id", "start_date", "end_date"} <= names)
        self.assertIn("200", operation["responses"])
