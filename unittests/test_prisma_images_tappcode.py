import base64
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from dojo.finding.prisma_images_identity import prepare_finding_identity
from dojo.finding.prisma_images_tappcode import tappcode_groups
from dojo.models import Engagement, Finding, Product, User
from dojo.models import Test as ScanTest
from unittests import test_prisma_images_identity as identity_tests

IMAGE = "registry/app:v1"


class TAppCodeGroupsTests(SimpleTestCase):
    def test_groups_by_tappcode_and_namespace_and_flags_missing_metadata(self):
        groups, keeps_original = tappcode_groups(IMAGE, [IMAGE], {IMAGE: [
            ("deploy-2", "container-2", "nu0166001", "ns-a"),
            ("deploy-1", "container-1", "nu0166001", "ns-a"),
            ("deploy-3", "container-3", "nu0166001", "ns-b"),
            ("deploy-4", "container-4", "", "ns-c"),
        ]})
        self.assertEqual({
            ("nu0166001", "ns-a"): [("deploy-1", "container-1"), ("deploy-2", "container-2")],
            ("nu0166001", "ns-b"): [("deploy-3", "container-3")],
        }, groups)
        self.assertTrue(keeps_original)

    def test_image_without_deployments_has_no_groups(self):
        self.assertEqual(({}, False), tappcode_groups(IMAGE, [], {}))


@override_settings(PROVIDER_CORE_ENGINE="https://search.example/",
                   CELERY_TASK_ALWAYS_EAGER=True, CELERY_TASK_EAGER_PROPAGATES=True)
class PrismaTAppCodeMigrationApiTests(APITestCase):
    fixtures = ["dojo_testdata.json"]
    target_a = "nu0166001-ns-a-app"
    target_b = "nu0166001-ns-b-app"

    def setUp(self):
        self.client.force_authenticate(User.objects.get(username="admin"))
        self.url = reverse("finding-bulk-migrate-prisma-tappcode-engagements")
        self.finding = Finding.objects.order_by("pk").first()
        Finding.objects.exclude(pk=self.finding.pk).update(active=False)
        ScanTest.objects.filter(pk=self.finding.test_id).update(title="ciclo_escaneo")
        self.engagement = self.finding.test.engagement
        Engagement.objects.filter(pk=self.engagement.pk).update(name="app", description="ITEM: IMAGES\nPROVIDER: PRISMA")
        source = identity_tests.PrismaIdentityTests().finding()
        Finding.objects.filter(pk=self.finding.pk).update(
            active=True, is_mitigated=False, description=source.description, service="app",
            impact=source.impact, unique_id_from_tool=source.unique_id_from_tool, mitigation=source.mitigation,
        )
        self.finding.refresh_from_db()
        self.finding.tags = ["prisma", "images"]
        self.finding.save()
        self.product = Product.objects.create(name="BPO_GD_NU0166001",
                                              description="Pagos\nCLASSID: BMC_APPLICATION",
                                              prod_type=self.engagement.product.prod_type)

    def migrate(self, client_class, rows, dry_run=False):
        client_class.return_value.get_runtime.return_value = [IMAGE]
        client_class.return_value.get_tappcode_deployments.return_value = {IMAGE: rows}
        response = self.client.post(self.url, {"engagement_names": ["app"], "dry_run": dry_run}, format="json")
        self.assertEqual(202, response.status_code, response.data)
        client_class.return_value.get_runtime.assert_called_once_with("app")
        self.finding.refresh_from_db()
        return response

    def target_findings(self, name):
        return Finding.objects.filter(test__engagement__product=self.product, test__engagement__name=name)

    @patch("dojo.finding.prisma_images_tappcode.EngineImageClient")
    def test_dry_run_does_not_create_engagements_or_move_findings(self, client_class):
        self.migrate(client_class, [("deploy-1", "container-1", "nu0166001", "ns-a")], dry_run=True)
        self.assertEqual(self.engagement.pk, self.finding.test.engagement_id)
        self.assertFalse(Engagement.objects.filter(name=self.target_a).exists())

    @patch("dojo.finding.prisma_images_tappcode.EngineImageClient")
    def test_moves_finding_to_tappcode_product_engagement_and_updates_service(self, client_class):
        old_id = self.finding.unique_id_from_tool
        source_test = self.finding.test
        source_test.tags = ["prisma"]
        source_test.save()
        self.migrate(client_class, [("deploy-1", "container-1", "nu0166001", "ns-a")])
        engagement = self.finding.test.engagement
        self.assertIn("prisma", [tag.name for tag in self.finding.test.tags.all()])
        self.assertEqual((self.target_a, self.product.pk), (engagement.name, engagement.product_id))
        self.assertEqual("ITEM: IMAGES\nPROVIDER: PRISMA", engagement.description)
        self.assertEqual("ciclo_escaneo", self.finding.test.title)
        self.assertEqual(self.target_a, self.finding.service)
        self.assertEqual(old_id, self.finding.unique_id_from_tool)

    @patch("dojo.finding.prisma_images_tappcode.EngineImageClient")
    def test_multiple_groups_move_to_first_and_copy_to_others(self, client_class):
        self.migrate(client_class, [("deploy-1", "container-1", "nu0166001", "ns-a"),
                                    ("deploy-2", "container-2", "nu0166001", "ns-b")])
        self.assertEqual(self.target_a, self.finding.test.engagement.name)
        copy = self.target_findings(self.target_b).get()
        self.assertEqual(self.target_b, copy.service)
        self.assertEqual(self.finding.unique_id_from_tool, copy.unique_id_from_tool)
        self.assertEqual(1, Engagement.objects.filter(product=self.product, name=self.target_a).count())

    @patch("dojo.finding.prisma_images_tappcode.EngineImageClient")
    def test_deployment_without_tappcode_keeps_original_and_copies_to_group(self, client_class):
        self.migrate(client_class, [("deploy-1", "container-1", "nu0166001", "ns-a"),
                                    ("deploy-2", "container-2", "", "")])
        self.assertEqual(self.engagement.pk, self.finding.test.engagement_id)
        self.assertEqual("app", self.finding.service)
        self.assertEqual(self.target_a, self.target_findings(self.target_a).get().service)

    @patch("dojo.finding.prisma_images_tappcode.EngineImageClient")
    def test_deployment_identity_is_rebuilt_with_group_deployments(self, client_class):
        values = prepare_finding_identity(self.finding, [IMAGE], {IMAGE: [("deploy-1", "container-1"),
                                                                          ("deploy-2", "container-2")]})
        Finding.objects.filter(pk=self.finding.pk).update(**{field: values[field] for field in
                                                              ("unique_id_from_tool", "description", "impact")})
        self.migrate(client_class, [("deploy-1", "container-1", "nu0166001", "ns-a"),
                                    ("deploy-2", "container-2", "nu0166001", "ns-b")])
        self.assertEqual("registry/app@deploy-1,container-1," + identity_tests.PrismaIdentityTests.suffix,
                         base64.b64decode(self.finding.unique_id_from_tool).decode())
        copy = self.target_findings(self.target_b).get()
        self.assertEqual("registry/app@deploy-2,container-2," + identity_tests.PrismaIdentityTests.suffix,
                         base64.b64decode(copy.unique_id_from_tool).decode())
        self.assertIn("Deployment:</strong> deploy-2", copy.description)

    @patch("dojo.finding.prisma_images_tappcode.EngineImageClient")
    def test_existing_finding_in_target_or_missing_product_keeps_original(self, client_class):
        target = Engagement.objects.create(name=self.target_a, product=self.product,
                                           target_start=self.engagement.target_start,
                                           target_end=self.engagement.target_end)
        existing = ScanTest.objects.create(engagement=target, test_type=self.finding.test.test_type,
                                           target_start=self.finding.test.target_start,
                                           target_end=self.finding.test.target_end)
        Finding.objects.filter(pk=self.finding.pk).first().copy(test=existing)
        self.migrate(client_class, [("deploy-1", "container-1", "nu0166001", "ns-a"),
                                    ("deploy-2", "container-2", "zz9999999", "ns-b")])
        self.assertEqual(self.engagement.pk, self.finding.test.engagement_id)
        self.assertEqual(1, self.target_findings(self.target_a).count())
        self.assertFalse(Engagement.objects.filter(name="zz9999999-ns-b-app").exists())

    @patch("dojo.finding.prisma_images_tappcode.EngineImageClient")
    def test_product_without_bmc_application_class_id_is_not_a_target(self, client_class):
        Product.objects.create(name="OTHER_NU0166001", description="CLASSID: OTHER",
                               prod_type=self.engagement.product.prod_type)
        Product.objects.filter(pk=self.product.pk).update(description="BMC_APPLICATION")
        self.migrate(client_class, [("deploy-1", "container-1", "nu0166001", "ns-a")])
        self.assertEqual(self.engagement.pk, self.finding.test.engagement_id)
        self.assertFalse(Engagement.objects.filter(name=self.target_a).exists())

    @override_settings(PROVIDER_CORE_ENGINE="")
    @patch("dojo.api_v2.views.migrate_prisma_tappcode_engagements_task")
    def test_requires_search_engine_superuser_and_engagement_names(self, task):
        self.assertEqual(503, self.client.post(self.url, {"engagement_names": ["app"]}, format="json").status_code)
        self.assertEqual(400, self.client.post(self.url, {"engagement_names": []}, format="json").status_code)
        self.client.force_authenticate(User.objects.create(username="tappcode-without-access", is_active=True))
        self.assertEqual(403, self.client.post(self.url, {"engagement_names": ["app"]}, format="json").status_code)
        task.apply_async.assert_not_called()


class TAppCodeTaskTests(SimpleTestCase):
    @patch("dojo.tasks.run_tappcode_migration")
    @patch("dojo.tasks.User.objects.get")
    def test_task_forwards_names_and_dry_run(self, get_user, migrate):
        from dojo.tasks import migrate_prisma_tappcode_engagements_task

        migrate_prisma_tappcode_engagements_task(42, ["app"], False)
        migrate.assert_called_once_with(get_user.return_value, ["app"], False)


class TAppCodeClientTests(SimpleTestCase):
    @override_settings(PROVIDER_CORE_ENGINE="https://search.example/")
    @patch("dojo.finding.prisma_images_identity.requests.Session")
    def test_client_returns_trimmed_tappcode_and_namespace(self, session_class):
        from dojo.finding.prisma_images_identity import EngineImageClient

        response = session_class.return_value.request.return_value
        response.status_code = 200
        response.json.return_value = {"deployments": [{"image": IMAGE, "deployment": "d", "containerName": "c",
                                                       "tappcode": " nu0166001 ", "namespace": None}]}
        client = EngineImageClient()
        self.assertEqual({IMAGE: [("d", "c", "nu0166001", "")]}, client.get_tappcode_deployments([IMAGE]))
        self.assertEqual({IMAGE: [("d", "c")]}, client.get_deployments([IMAGE]))
