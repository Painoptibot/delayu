from django.contrib import admin

from delayu.models_property import (
    PropertyBasisDocument,
    PropertyEncumbrance,
    PropertyExtract,
    PropertyImportBatch,
    PropertyLegalState,
    PropertyObject,
    PropertyPrevRecordCase,
    PropertyPrevRecordEvent,
    PropertyRight,
    PropertySubject,
    PropertySubjectVersion,
    PropertyValue,
    PropertyVersion,
)
from delayu.models_property_claims import (
    Claim,
    ClaimBatch,
    CourtDecision,
    CourtHearing,
    DebtorList,
    Enforcement,
    EnforcementEvent,
    Lawsuit,
    Restructuring,
    RestructuringItem,
)
from delayu.models_property_contracts import (
    CalcMethod,
    CalcParameter,
    CalcParameterValue,
    FinancialObligation,
    IndexationRun,
    LeaseAgreement,
    LeaseContract,
    LeaseContractObject,
    ObligationTerms,
    PenaltyRule,
    PropertyAccrual,
)
from delayu.models_property_docs import (
    DocumentApprovalStep,
    DocumentSignature,
    PropertyDocument,
)
from delayu.models_property_holder import HolderRequest
from delayu.models_property_integrations import (
    GarImport,
    GarObject,
    PropertyExchange,
    PropertyIntegrationSettings,
)
from delayu.models_property_migration import LegacyIdMap, MigrationIssue, MigrationRun
from delayu.models_property_payments import (
    Payment,
    PaymentAllocation,
    PaymentClarification,
    PaymentImport,
    PaymentRefund,
    PeriodClosing,
    PropertySettings,
)
from delayu.models_property_reports import (
    PrintTemplateRevision,
    PropertyQuery,
    PropertyReportRun,
    PropertyReportSubscription,
)


class PropertyVersionInline(admin.TabularInline):
    model = PropertyVersion
    extra = 0
    fields = ("valid_from", "valid_to", "changed_fields", "basis", "author", "note")
    readonly_fields = fields
    can_delete = False


class PropertyRightInline(admin.TabularInline):
    model = PropertyRight
    extra = 0
    fk_name = "object"
    raw_id_fields = ("holder", "basis", "termination_basis")


class PropertyEncumbranceInline(admin.TabularInline):
    model = PropertyEncumbrance
    extra = 0
    fk_name = "object"
    raw_id_fields = ("beneficiary", "basis", "termination_basis")


@admin.register(PropertyObject)
class PropertyObjectAdmin(admin.ModelAdmin):
    list_display = ("reg_number", "name", "kind", "subsection", "status", "in_treasury", "subsystem")
    list_filter = ("subsystem", "subsection", "kind", "status", "in_treasury")
    search_fields = ("reg_number", "name", "address", "cadastral_number", "legacy_id")
    raw_id_fields = ("parent", "holder", "created_by")
    readonly_fields = ("reg_number", "subsection", "created_at", "updated_at")
    inlines = (PropertyRightInline, PropertyEncumbranceInline, PropertyVersionInline)


@admin.register(PropertySubject)
class PropertySubjectAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "inn", "ogrn", "is_balance_holder", "is_active", "subsystem")
    list_filter = ("subsystem", "kind", "is_balance_holder", "is_active")
    search_fields = ("name", "short_name", "inn", "ogrn", "legacy_id")
    raw_id_fields = ("organization",)


@admin.register(PropertySubjectVersion)
class PropertySubjectVersionAdmin(admin.ModelAdmin):
    list_display = ("subject", "valid_to", "changed_fields", "author")
    raw_id_fields = ("subject", "author")


@admin.register(PropertyBasisDocument)
class PropertyBasisDocumentAdmin(admin.ModelAdmin):
    list_display = ("__str__", "issuer", "subsystem")
    list_filter = ("subsystem", "kind")
    search_fields = ("number", "title", "issuer")
    raw_id_fields = ("document",)


@admin.register(PropertyLegalState)
class PropertyLegalStateAdmin(admin.ModelAdmin):
    list_display = ("object", "kind", "date_from", "date_to")
    list_filter = ("kind",)
    raw_id_fields = ("object", "basis", "termination_basis")


@admin.register(PropertyValue)
class PropertyValueAdmin(admin.ModelAdmin):
    list_display = ("object", "kind", "amount", "date")
    list_filter = ("kind",)
    raw_id_fields = ("object", "basis")


@admin.register(PropertyExtract)
class PropertyExtractAdmin(admin.ModelAdmin):
    list_display = ("number", "issued_at", "on_date", "recipient", "author")
    search_fields = ("number", "recipient")
    raw_id_fields = ("items", "document", "author")


@admin.register(PropertyImportBatch)
class PropertyImportBatchAdmin(admin.ModelAdmin):
    list_display = ("file_name", "status", "total", "valid", "applied", "created_at")
    list_filter = ("status",)
    exclude = ("rows",)


class PropertyPrevRecordEventInline(admin.TabularInline):
    model = PropertyPrevRecordEvent
    extra = 0
    raw_id_fields = ("document", "author")


@admin.register(PropertyPrevRecordCase)
class PropertyPrevRecordCaseAdmin(admin.ModelAdmin):
    list_display = ("number", "cadastral_number", "object_kind", "stage", "result", "objection_deadline")
    list_filter = ("subsystem", "stage", "result", "object_kind")
    search_fields = ("number", "cadastral_number", "address")
    raw_id_fields = ("candidate", "assignee")
    inlines = (PropertyPrevRecordEventInline,)


class LeaseContractObjectInline(admin.TabularInline):
    model = LeaseContractObject
    extra = 0
    raw_id_fields = ("object",)


class LeaseAgreementInline(admin.TabularInline):
    model = LeaseAgreement
    extra = 0
    raw_id_fields = ("document", "author")


class FinancialObligationInline(admin.TabularInline):
    model = FinancialObligation
    extra = 0
    fields = ("kind", "method", "periodicity", "due_rule", "due_day", "penalty_rule", "date_from", "date_to", "accrued_to")
    readonly_fields = ("accrued_to",)


@admin.register(LeaseContract)
class LeaseContractAdmin(admin.ModelAdmin):
    list_display = ("number", "signed_at", "kind", "status", "tenant", "date_from", "date_to")
    list_filter = ("subsystem", "kind", "status")
    search_fields = ("number", "tenant__name", "tenant__inn", "legacy_id")
    raw_id_fields = ("lessor", "tenant", "created_by")
    inlines = (LeaseContractObjectInline, FinancialObligationInline, LeaseAgreementInline)


class ObligationTermsInline(admin.TabularInline):
    model = ObligationTerms
    extra = 0
    raw_id_fields = ("agreement", "indexation", "author")


@admin.register(FinancialObligation)
class FinancialObligationAdmin(admin.ModelAdmin):
    list_display = ("contract", "kind", "method", "periodicity", "accrued_to")
    list_filter = ("kind", "periodicity")
    raw_id_fields = ("contract", "method", "penalty_rule")
    inlines = (ObligationTermsInline,)


class CalcParameterValueInline(admin.TabularInline):
    model = CalcParameterValue
    extra = 0


@admin.register(CalcParameter)
class CalcParameterAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "unit", "subsystem")
    list_filter = ("subsystem",)
    inlines = (CalcParameterValueInline,)


@admin.register(CalcMethod)
class CalcMethodAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "formula", "is_active", "subsystem")
    list_filter = ("subsystem", "is_active")


@admin.register(PenaltyRule)
class PenaltyRuleAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "kind", "value", "grace_days", "subsystem")


@admin.register(PropertyAccrual)
class PropertyAccrualAdmin(admin.ModelAdmin):
    list_display = ("contract", "kind", "period_from", "period_to", "due_date", "amount", "uin")
    list_filter = ("kind",)
    search_fields = ("contract__number", "uin")
    raw_id_fields = ("obligation", "contract", "adjusts", "author")


@admin.register(IndexationRun)
class IndexationRunAdmin(admin.ModelAdmin):
    list_display = ("effective_from", "param_code", "coefficient", "status", "created_at")
    list_filter = ("status",)
    exclude = ("items",)


@admin.register(PropertySettings)
class PropertySettingsAdmin(admin.ModelAdmin):
    list_display = ("subsystem", "payee_name", "payee_inn", "allocation_order")


@admin.register(PaymentImport)
class PaymentImportAdmin(admin.ModelAdmin):
    list_display = ("file_name", "file_format", "total", "created", "duplicates", "allocated", "amount", "created_at")
    list_filter = ("file_format",)
    raw_id_fields = ("author",)


class PaymentAllocationInline(admin.TabularInline):
    model = PaymentAllocation
    extra = 0
    raw_id_fields = ("contract", "obligation", "author", "cancelled_by")


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("date", "doc_number", "payer_name", "payer_inn", "amount", "status", "contract")
    list_filter = ("status",)
    search_fields = ("payer_name", "payer_inn", "doc_number", "uin", "purpose")
    raw_id_fields = ("contract", "source", "author")
    inlines = [PaymentAllocationInline]


@admin.register(PaymentRefund)
class PaymentRefundAdmin(admin.ModelAdmin):
    list_display = ("number", "date", "amount", "status", "payment")
    list_filter = ("status",)
    raw_id_fields = ("payment", "author")


@admin.register(PaymentClarification)
class PaymentClarificationAdmin(admin.ModelAdmin):
    list_display = ("number", "date", "payment", "reason")
    raw_id_fields = ("payment", "author")


@admin.register(PeriodClosing)
class PeriodClosingAdmin(admin.ModelAdmin):
    list_display = ("closed_to", "subsystem", "author", "created_at")
    raw_id_fields = ("author",)


@admin.register(MigrationRun)
class MigrationRunAdmin(admin.ModelAdmin):
    list_display = ("number", "subsystem", "source_kind", "transition_date", "status", "started_at", "finished_at")
    list_filter = ("status", "subsystem")
    raw_id_fields = ("author",)


@admin.register(MigrationIssue)
class MigrationIssueAdmin(admin.ModelAdmin):
    list_display = ("run", "stage", "entity", "legacy_id", "level", "message", "resolved")
    list_filter = ("level", "entity", "resolved")
    search_fields = ("legacy_id", "message")
    raw_id_fields = ("run",)


@admin.register(LegacyIdMap)
class LegacyIdMapAdmin(admin.ModelAdmin):
    list_display = ("subsystem", "entity", "legacy_id", "target_id", "updated_at")
    list_filter = ("entity", "subsystem")
    search_fields = ("legacy_id",)
    raw_id_fields = ("run",)


@admin.register(DebtorList)
class DebtorListAdmin(admin.ModelAdmin):
    list_display = ("subsystem", "on_date", "count", "debt", "penalty", "author", "created_at")
    list_filter = ("subsystem",)
    raw_id_fields = ("author",)


@admin.register(ClaimBatch)
class ClaimBatchAdmin(admin.ModelAdmin):
    list_display = ("subsystem", "on_date", "count", "total", "author", "created_at")
    list_filter = ("subsystem",)
    raw_id_fields = ("author",)


@admin.register(Claim)
class ClaimAdmin(admin.ModelAdmin):
    list_display = ("number", "date", "contract", "tenant", "debt", "penalty", "due_date", "status")
    list_filter = ("status", "delivery", "subsystem")
    search_fields = ("number", "contract__number", "tenant__name", "tenant__inn", "tracking")
    raw_id_fields = ("contract", "tenant", "batch", "correspondence", "document", "author")


class CourtHearingInline(admin.TabularInline):
    model = CourtHearing
    extra = 0
    fields = ("starts_at", "instance", "kind", "room", "judge", "result")


class CourtDecisionInline(admin.TabularInline):
    model = CourtDecision
    extra = 0
    fields = ("instance", "decided_at", "effective_at", "result", "awarded_debt", "awarded_penalty", "awarded_costs",
              "applied_at")
    readonly_fields = ("applied_at",)


@admin.register(Lawsuit)
class LawsuitAdmin(admin.ModelAdmin):
    list_display = ("number", "case_number", "contract", "defendant", "court_kind", "price", "state_duty", "status", "result")
    list_filter = ("status", "court_kind", "procedure", "result", "subsystem")
    search_fields = ("number", "case_number", "contract__number", "defendant__name", "defendant__inn")
    raw_id_fields = ("claim", "contract", "defendant", "lawyer", "document", "author")
    inlines = (CourtHearingInline, CourtDecisionInline)


class EnforcementEventInline(admin.TabularInline):
    model = EnforcementEvent
    extra = 0
    fields = ("date", "text", "author")
    raw_id_fields = ("author",)


@admin.register(Enforcement)
class EnforcementAdmin(admin.ModelAdmin):
    list_display = ("writ_number", "writ_date", "lawsuit", "amount", "status", "ip_number")
    list_filter = ("status",)
    search_fields = ("writ_number", "ip_number", "lawsuit__number", "lawsuit__case_number")
    raw_id_fields = ("lawsuit", "author")
    inlines = (EnforcementEventInline,)


class RestructuringItemInline(admin.TabularInline):
    model = RestructuringItem
    extra = 0
    fields = ("due_date", "amount")


@admin.register(Restructuring)
class RestructuringAdmin(admin.ModelAdmin):
    list_display = ("number", "kind", "signed_at", "contract", "amount", "penalty_waived", "status")
    list_filter = ("kind", "status", "subsystem")
    search_fields = ("number", "contract__number", "contract__tenant__name")
    raw_id_fields = ("contract", "lawsuit", "author")
    inlines = (RestructuringItemInline,)


class DocumentApprovalStepInline(admin.TabularInline):
    model = DocumentApprovalStep
    extra = 0
    fields = ("order", "name", "approver", "status", "comment", "decided_at")
    raw_id_fields = ("approver",)


class DocumentSignatureInline(admin.TabularInline):
    model = DocumentSignature
    extra = 0
    fields = ("signer_name", "cert_serial", "signing_time", "format", "status", "backend")
    readonly_fields = fields
    can_delete = False


@admin.register(PropertyDocument)
class PropertyDocumentAdmin(admin.ModelAdmin):
    list_display = ("pk", "direction", "category", "title", "status", "sed_status", "sed_number", "created_at")
    list_filter = ("direction", "category", "status", "sed_status", "subsystem")
    search_fields = ("title", "counterparty", "ext_number", "sed_number", "correspondence__reg_number")
    raw_id_fields = ("subject", "property_object", "contract", "claim", "lawsuit", "file", "correspondence", "route", "author",
                     "assignee", "task")
    filter_horizontal = ("attachments",)
    readonly_fields = ("sed_uid",)
    inlines = (DocumentApprovalStepInline, DocumentSignatureInline)


@admin.register(HolderRequest)
class HolderRequestAdmin(admin.ModelAdmin):
    list_display = ("number", "kind", "holder", "object", "status", "effective_date", "created_at", "reviewed_at")
    list_filter = ("kind", "status", "subsystem")
    search_fields = ("number", "holder__name", "holder__inn", "object__reg_number")
    raw_id_fields = ("holder", "object", "source_file", "author", "reviewer", "basis", "result_object")
    filter_horizontal = ("files",)


@admin.register(PropertyQuery)
class PropertyQueryAdmin(admin.ModelAdmin):
    list_display = ("name", "entity", "owner", "shared", "updated_at")
    list_filter = ("entity", "shared", "subsystem")
    search_fields = ("name",)
    raw_id_fields = ("owner", "organization")


@admin.register(PropertyReportSubscription)
class PropertyReportSubscriptionAdmin(admin.ModelAdmin):
    list_display = ("name", "report_code", "query", "frequency", "is_active", "next_run_at", "last_run_at")
    list_filter = ("frequency", "is_active", "subsystem")
    search_fields = ("name",)
    raw_id_fields = ("owner", "query")
    filter_horizontal = ("recipients",)


@admin.register(PropertyReportRun)
class PropertyReportRunAdmin(admin.ModelAdmin):
    list_display = ("subscription", "status", "rows", "created_at")
    list_filter = ("status",)
    raw_id_fields = ("subscription", "document")


@admin.register(PrintTemplateRevision)
class PrintTemplateRevisionAdmin(admin.ModelAdmin):
    list_display = ("template", "note", "author", "created_at")
    raw_id_fields = ("template", "author")


@admin.register(PropertyIntegrationSettings)
class PropertyIntegrationSettingsAdmin(admin.ModelAdmin):
    list_display = ("subsystem", "transport", "mnemonic", "test_mode", "urn")


@admin.register(PropertyExchange)
class PropertyExchangeAdmin(admin.ModelAdmin):
    list_display = ("service", "key", "status", "transport", "created_at", "answered_at")
    list_filter = ("service", "status", "transport")
    search_fields = ("key", "message_id")
    raw_id_fields = ("object", "subject", "accruals", "basis", "author", "applied_by")


@admin.register(GarImport)
class GarImportAdmin(admin.ModelAdmin):
    list_display = ("region", "file_name", "version", "created", "updated", "deactivated", "created_at")


@admin.register(GarObject)
class GarObjectAdmin(admin.ModelAdmin):
    list_display = ("full_address", "kind", "level", "is_active")
    list_filter = ("region", "kind", "is_active")
    search_fields = ("full_address", "guid")
