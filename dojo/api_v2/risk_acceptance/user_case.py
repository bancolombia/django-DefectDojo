import logging
from dojo.api_v2.api_error import ApiError
from dojo.utils import sla_expiration_risk_acceptance, get_product
from django.utils import timezone
from dateutil.relativedelta import relativedelta
from dojo.models import Finding, Risk_Acceptance
from dojo.authorization.authorization import user_has_permission
from dojo.authorization.roles_permissions import Permissions
from dojo.risk_acceptance.helper import (
    add_findings_to_risk_acceptance,
    remove_finding_from_risk_acceptance,
)
from dojo.risk_acceptance.risk_pending import abuse_control, risk_acceptance_decline
import dojo.risk_acceptance.risk_pending as rp_helper
logger = logging.getLogger(__name__)



class UseCaseRiskAcceptance:

    def __init__(self, validate_data: dict, request):
        self.__request = request
        self.__user = request.user
        self.__validate_data = validate_data 
        self.__accepted_findings = validate_data["accepted_findings"]
        self.__is_long_risk_acceptance = validate_data["long_term_acceptance"]
        self.__product = get_product(self.__accepted_findings[0])
        self.__product_type = self.__product.prod_type 
        self.__engagement = validate_data["accepted_findings"][0].test.engagement
        self.__severity = self.__get_severity()
        self.__priority = self.__get_priority()
    
    @property
    def user(self):
        return self.__user

    @property
    def validate_data(self):
        return self.__validate_data
    
    def __get_priority(self):
        self.__severity = self.__get_severity()
    
    def __get_severity(self) -> str:
        """Get the severity of the risk acceptance based on the accepted findings."""
        if self.__accepted_findings:
            return self.__accepted_findings[0].severity.lower()

    def __asigned_owner(self) -> dict:
        """Assign the owner of the risk acceptance to the user making the request if no owner is provided in the request data."""
        data = self.__validate_data
        if "owner" not in data or data["owner"] is None:
            data["owner"] = self.__user
        return data

    def __asigned_expiration_date(self) -> dict:
        if (
            self.user.is_superuser or 
            rp_helper.role_has_exclusive_permissions(self.user)
            and self.__validate_data["expiration_date"]
            ):
                return self.__validate_data["expiration_date"]
        expiration_delta_days = sla_expiration_risk_acceptance(
            "RiskAcceptanceExpiration"
        )
        expiration_date = timezone.now() + relativedelta(
            days=expiration_delta_days.get(self.__validate_data["severity"])
        )
        self.__validate_data["expiration_date"] = expiration_date
    
    def __asigned_severity(self) -> dict:
        """Assign the severity of the risk acceptance based on the accepted findings if no severity is provided in the request data."""
        if self.__validate_data["accepted_findings"]:
            self.__validate_data["severity"] = self.__get_severity() 

    def __validate_findings_black_list(self) -> bool:
        """Validate black list findings"""
        for finding in self.__validate_data["accepted_findings"]:
            if (
                rp_helper.validate_list_findings(finding)
                    and (
                        self.__user.is_superuser
                        or rp_helper.role_has_exclusive_permissions(self.__user)
                    )
                    is False
                ):
                raise ApiError.bad_request(
                    f"The finding {finding.id} with vulnerability id {finding.vulnerability_ids}-{finding.vuln_id_from_tool} is on the black list")
    
    def __asigned_status(self, risk_acceptance):
        """Assign the status of the risk acceptance based on the accepted findings."""
        if self.user.is_superuser or rp_helper.role_has_exclusive_permissions(self.user):
            risk_acceptance.accepted_findings.update(
                active=False,
                risk_status="Risk Accepted",
                risk_accepted=True,
                verified=True
            )
    
    def __save(self, risk_acceptance):
        risk_acceptance.save()

    def __asigned_engagement(self, risk_acceptance):
        """Assign the engagement to the risk acceptance based on the request data."""
        risk_acceptance.engagement_set.add(self.__engagement)

    def __create_risk_acceptance(self) -> Risk_Acceptance:
        """Create the risk acceptance with the validated data."""


        data = self.__validate_data
        instance =  Risk_Acceptance.objects.create(
            name=data.get("name"),
            recommendation_details=data.get("recommendation_details"),
            owner=data.get("owner"),
            severity=data.get("severity"),
            expiration_date=data.get("expiration_date"),
        )
        findings = data.get("accepted_findings")
        instance.accepted_findings.set(findings)
        instance.save()
        return instance
    
    def __abuse_control(self):
        results = []
        for finding in self.__accepted_findings:
            results.append(abuse_control(
                self.__user,
                finding,
                self.__product,
                self.__product_type,
                self.__is_long_risk_acceptance
            ))

    def execute(self) -> dict:
        """Execute the use case and return the validated data with the assigned owner and expiration date."""
        self.__asigned_owner()
        self.__asigned_severity()
        self.__asigned_expiration_date()
        self.__abuse_control()
        self.__validate_findings_black_list()
        instance = self.__create_risk_acceptance()
        self.__asigned_engagement(instance)
        self.__asigned_status(instance)
        self.__save(instance)
        return instance


class UseCaseRiskAcceptanceFindingAction:
    EVENT_ACCEPT = "accept"
    EVENT_ACCEPT_LEGACY = "accepte"
    EVENT_REJECT = "reject"
    EVENT_DELETE = "delete"

    EVENT_PERMISSION = {
        EVENT_ACCEPT: Permissions.Risk_Acceptance,
        EVENT_REJECT: Permissions.Risk_Unaccept,
        EVENT_DELETE: Permissions.Risk_Acceptance_Delete,
    }

    def __init__(self, risk_acceptance: Risk_Acceptance, finding: Finding, event: str, user):
        self._risk_acceptance = risk_acceptance
        self._finding = finding
        self._event = (event or "").strip().lower()
        self._user = user

    def _normalize_event(self):
        if self._event == self.EVENT_ACCEPT_LEGACY:
            return self.EVENT_ACCEPT
        return self._event

    def _validate_permission(self, normalized_event: str):
        permission = self.EVENT_PERMISSION.get(normalized_event)
        if permission is None:
            raise ApiError.bad_request(
                detail=f"Invalid event '{self._event}'. Allowed: accept, accepte, reject, delete",
            )
        if not user_has_permission(self._user, self._risk_acceptance, permission):
            raise ApiError.forbidden(
                detail=f"You do not have permission to execute '{normalized_event}' action",
            )

    def _validate_finding_relation(self, normalized_event: str):
        is_linked = self._risk_acceptance.accepted_findings.filter(id=self._finding.id).exists()

        if normalized_event == self.EVENT_ACCEPT:
            engagement = self._risk_acceptance.engagement
            if engagement and self._finding.test.engagement_id != engagement.id:
                raise ApiError.bad_request(
                    detail="Finding engagement does not match risk acceptance engagement",
                )
            return

        if not is_linked:
            raise ApiError.bad_request(
                detail="Finding is not linked to this risk acceptance",
            )

    def execute(self):
        normalized_event = self._normalize_event()
        self._validate_permission(normalized_event)
        self._validate_finding_relation(normalized_event)

        if normalized_event == self.EVENT_ACCEPT:
            add_findings_to_risk_acceptance(self._user, self._risk_acceptance, [self._finding])
            return {
                "event": normalized_event,
                "finding_id": self._finding.id,
                "risk_acceptance_id": self._risk_acceptance.id,
                "message": "Finding accepted into risk acceptance successfully",
            }

        if normalized_event == self.EVENT_REJECT:
            response = risk_acceptance_decline(
                eng=self._risk_acceptance.engagement,
                finding=self._finding,
                risk_acceptance=self._risk_acceptance,
            )
            if response.status != "OK":
                raise ApiError.precondition_failed(detail=response.message)
            return {
                "event": normalized_event,
                "finding_id": self._finding.id,
                "risk_acceptance_id": self._risk_acceptance.id,
                "message": response.message,
            }

        remove_finding_from_risk_acceptance(self._user, self._risk_acceptance, self._finding)
        return {
            "event": normalized_event,
            "finding_id": self._finding.id,
            "risk_acceptance_id": self._risk_acceptance.id,
            "message": "Finding removed from risk acceptance successfully",
        }