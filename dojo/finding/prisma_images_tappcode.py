import logging

from bs4 import BeautifulSoup
from django.db import transaction

from dojo.finding.prisma_images_identity import (
    EngineImageClient,
    EngineLookupError,
    description_fields,
    prepare_finding_identity,
    prisma_images_identity_findings,
    select_deployment_pairs,
)
from dojo.models import Engagement, Finding, Product, Test

logger = logging.getLogger(__name__)

ENGAGEMENT_COPY_FIELDS = ("description", "version", "target_start", "target_end", "lead", "status", "engagement_type",
                          "build_id", "commit_hash", "branch_tag", "source_code_management_uri",
                          "deduplication_on_engagement")
TEST_COPY_FIELDS = ("test_type", "scan_type", "title", "description", "target_start", "target_end", "environment",
                    "lead", "version", "build_id", "commit_hash", "branch_tag")
PRODUCT_CLASS_ID = "CLASSID: BMC_APPLICATION"
ENGAGEMENT_NAME_MAX_LENGTH = Engagement._meta.get_field("name").max_length


def target_engagement_name(tappcode, namespace, engagement_name):
    return f"{tappcode}-{namespace}-{engagement_name}"


def finding_image(finding):
    fields = description_fields(BeautifulSoup(finding.description or "", "html.parser"))
    impact = dict(line.partition(":")[::2] for line in (finding.impact or "").splitlines() if ":" in line)
    registry = impact.get("Registry", fields.get("Registry", "")).strip()
    repository = impact.get("Repository", fields.get("Repository", "")).strip()
    tag = fields.get("Tag", impact.get("Tag", "")).strip()
    if not registry or not repository:
        raise ValueError("Registry and Repository are required to resolve the image.")
    return f"{registry}/{repository}:{tag}", "Deployment" in fields and "Container Name" in fields


def tappcode_groups(image, runtime_images, deployments_by_image):
    """Group runtime deployments by (tappcode, namespace) like the extractor does.

    Deployments without tappcode or namespace keep the finding in its original engagement.
    """
    groups, keeps_original = {}, False
    for deployment, container, tappcode, namespace in select_deployment_pairs(image, runtime_images,
                                                                              deployments_by_image):
        if tappcode and namespace:
            groups.setdefault((tappcode, namespace), set()).add((deployment, container))
        else:
            keeps_original = True
    return {key: sorted(pairs) for key, pairs in sorted(groups.items())}, keeps_original


class TargetResolver:
    def __init__(self):
        self.products = {}
        self.engagements = {}
        self.tests = {}

    def product(self, tappcode):
        key = tappcode.casefold()
        if key not in self.products:
            products = list(Product.objects.filter(name__icontains=tappcode,
                                                   description__icontains=PRODUCT_CLASS_ID).order_by("pk")[:2])
            if len(products) == 1:
                self.products[key] = (products[0], None)
            elif products:
                self.products[key] = (None, f"More than one {PRODUCT_CLASS_ID} product name contains tappcode {tappcode}.")
            else:
                self.products[key] = (None, f"No {PRODUCT_CLASS_ID} product name contains tappcode {tappcode}.")
        return self.products[key]

    def engagement(self, product, name, source=None):
        key = (product.pk, name)
        if self.engagements.get(key) is None:
            self.engagements[key] = Engagement.objects.filter(product=product, name=name).order_by("pk").first()
            if self.engagements[key] is None and source is not None:
                engagement = Engagement(product=product, name=name,
                                        **{field: getattr(source, field) for field in ENGAGEMENT_COPY_FIELDS})
                engagement.save()
                self.engagements[key] = engagement
                logger.info("Prisma tappcode migration created engagement_id=%s name=%s product_id=%s",
                            engagement.pk, name, product.pk)
        return self.engagements[key]

    def test(self, engagement, source):
        key = (engagement.pk, source.test_type_id, source.title)
        if key not in self.tests:
            test = Test.objects.filter(engagement=engagement, test_type_id=source.test_type_id,
                                       title=source.title).order_by("pk").first()
            if test is None:
                test = Test(engagement=engagement, **{field: getattr(source, field) for field in TEST_COPY_FIELDS})
                test.save()
                test.tags.set(list(source.tags.all()))
            self.tests[key] = test
        return self.tests[key]

    def has_conflict(self, product, name, unique_id, finding_id):
        engagement = self.engagement(product, name)
        return engagement is not None and Finding.objects.filter(
            test__engagement=engagement, unique_id_from_tool=unique_id).exclude(pk=finding_id).exists()


def plan_finding(finding, engagement, runtime_images, deployments, resolver, planned):
    """Return the destination engagements for a finding and per-group skip reasons."""
    image, deployment_identity = finding_image(finding)
    groups, keeps_original = tappcode_groups(image, runtime_images, deployments)
    targets, skipped = [], []
    for (tappcode, namespace), pairs in groups.items():
        name = target_engagement_name(tappcode, namespace, engagement.name)
        if len(name) > ENGAGEMENT_NAME_MAX_LENGTH:
            skipped.append(f"Engagement name {name} exceeds {ENGAGEMENT_NAME_MAX_LENGTH} characters.")
            continue
        product, reason = resolver.product(tappcode)
        if product is None:
            skipped.append(reason)
            continue
        if deployment_identity:
            values = prepare_finding_identity(finding, [image], {image: pairs})
            values = {field: values[field] for field in ("unique_id_from_tool", "description", "impact")}
        else:
            values = {"unique_id_from_tool": finding.unique_id_from_tool, "description": finding.description,
                      "impact": finding.impact}
        key = (product.pk, name, values["unique_id_from_tool"])
        if key in planned or resolver.has_conflict(product, name, values["unique_id_from_tool"], finding.pk):
            skipped.append(f"Engagement {name} already has a finding with the same unique_id_from_tool.")
            continue
        planned.add(key)
        targets.append({"product": product, "name": name, "values": values})
    return targets, keeps_original, groups, skipped


def migrate_engagement(engagement, queryset, runtime_images, deployments, dry_run, resolver=None):
    resolver = resolver or TargetResolver()
    result = {"engagement_id": engagement.pk, "name": engagement.name, "runtime_images": len(runtime_images),
              "would_move": 0, "moved": 0, "would_copy": 0, "copied": 0, "without_groups": 0,
              "engagements": set(), "skipped": []}
    plans, planned = [], set()
    for finding in queryset.filter(test__engagement_id=engagement.pk).select_related("test").iterator(chunk_size=500):
        try:
            targets, keeps_original, groups, skipped = plan_finding(
                finding, engagement, runtime_images, deployments, resolver, planned)
        except ValueError as error:
            result["skipped"].append({"id": finding.pk, "reason": str(error)})
            continue
        result["skipped"].extend({"id": finding.pk, "reason": reason} for reason in skipped)
        if not groups:
            result["without_groups"] += 1
            continue
        if not targets:
            continue
        move = None if keeps_original else targets[0]
        copies = targets if keeps_original else targets[1:]
        result["would_move"] += move is not None
        result["would_copy"] += len(copies)
        result["engagements"].update(target["name"] for target in targets)
        plans.append((finding, move, copies))
    result["engagements"] = sorted(result["engagements"])
    if dry_run or not plans:
        return result
    with transaction.atomic():
        locked = {finding.pk: finding for finding in Finding.objects.filter(pk__in=[plan[0].pk for plan in plans])
                  .select_for_update(of=("self",)).order_by("pk")}
        for original, move, copies in plans:
            finding = locked.get(original.pk)
            if finding is None or any(getattr(finding, field) != getattr(original, field)
                                      for field in ("test_id", "unique_id_from_tool", "description", "impact")):
                result["skipped"].append({"id": original.pk, "reason": "Finding changed during migration; retry."})
                continue
            for target in copies:
                test = resolver.test(resolver.engagement(target["product"], target["name"], engagement), finding.test)
                copy = finding.copy(test=test)
                Finding.objects.filter(pk=copy.pk).update(service=target["name"], **target["values"])
                result["copied"] += 1
            if move is not None:
                test = resolver.test(resolver.engagement(move["product"], move["name"], engagement), finding.test)
                Finding.objects.filter(pk=finding.pk).update(test=test, service=move["name"], **move["values"])
                result["moved"] += 1
    return result


def run_tappcode_migration(user, engagement_names, dry_run):
    names = sorted({name.strip() for name in engagement_names if name and name.strip()})
    eligible = prisma_images_identity_findings(user)
    engagements = list(Engagement.objects.filter(name__in=names, pk__in=eligible.values("test__engagement_id"))
                       .order_by("pk"))
    totals = {"processed": 0, "would_move": 0, "moved": 0, "would_copy": 0, "copied": 0, "without_groups": 0,
              "skipped": 0, "errors": 0, "not_found": sorted(set(names) - {engagement.name for engagement in engagements})}
    logger.info("Prisma tappcode migration started user=%s dry_run=%s engagements=%s not_found=%s",
                user.pk, dry_run, len(engagements), totals["not_found"])
    if not engagements:
        return totals
    client, resolver, runtime = EngineImageClient(), TargetResolver(), {}
    try:
        for engagement in engagements:
            totals["processed"] += 1
            try:
                if engagement.name not in runtime:
                    images = client.get_runtime(engagement.name)
                    runtime[engagement.name] = (images, client.get_tappcode_deployments(images))
                images, deployments = runtime[engagement.name]
                result = migrate_engagement(engagement, eligible, images, deployments, dry_run, resolver=resolver)
            except EngineLookupError as error:
                totals["errors"] += 1
                logger.warning("Prisma tappcode migration engagement_id=%s failed: %s", engagement.pk, error)
                continue
            for field in ("would_move", "moved", "would_copy", "copied", "without_groups"):
                totals[field] += result[field]
            totals["skipped"] += len(result["skipped"])
            for skipped in result["skipped"]:
                logger.debug("Prisma tappcode migration finding_id=%s skipped: %s", skipped["id"], skipped["reason"])
            logger.info(
                "Prisma tappcode migration progress %s/%s engagement_id=%s name=%s runtime_images=%s targets=%s "
                "would_move=%s moved=%s would_copy=%s copied=%s without_groups=%s skipped=%s",
                totals["processed"], len(engagements), engagement.pk, engagement.name, result["runtime_images"],
                result["engagements"], result["would_move"], result["moved"], result["would_copy"],
                result["copied"], result["without_groups"], len(result["skipped"]))
    finally:
        client.close()
    logger.info("Prisma tappcode migration finished user=%s dry_run=%s totals=%s", user.pk, dry_run, totals)
    return totals
