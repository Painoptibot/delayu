"""Экраны АИС УЖВ: массовые операции."""

from django.contrib import messages
from django.shortcuts import redirect
from django.views import View
from delayu.mixins import ModulePermissionMixin
from delayu.services.access import user_can
from delayu.uzhv.base import UzhvSubsystemMixin, _can

class UzhvBulkActionView(UzhvSubsystemMixin, ModulePermissionMixin, View):
    """Массовый экспорт и смена статуса в реестрах УЖВ."""

    def post(self, request):
        from delayu.services.uzhv_bulk import (
            bulk_close_contracts,
            bulk_set_appeal_assignee,
            bulk_set_appeal_status,
            bulk_set_case_assignee,
            bulk_set_case_status,
            bulk_set_court_case_status,
            bulk_set_inspection_status,
            bulk_set_interagency_status,
            bulk_set_admin_protocol_status,
            bulk_set_orphan_housing_status,
            bulk_set_young_family_meets_criteria,
            bulk_set_young_family_program,
            bulk_set_prescription_status,
            export_admin_protocols_csv,
            export_appeals_csv,
            export_cases_csv,
            export_citizens_csv,
            export_contracts_csv,
            export_court_cases_csv,
            export_inspections_csv,
            export_interagency_csv,
            export_orphans_csv,
            export_prescriptions_csv,
            export_young_families_csv,
        )

        sub = self.get_subsystem()
        entity = request.POST.get("entity", "")
        action = request.POST.get("action", "")
        ids = [int(x) for x in request.POST.getlist("ids") if str(x).isdigit()]
        if not ids:
            messages.warning(request, "Не выбрано ни одной записи")
            return redirect(request.POST.get("next") or "uzhv-hub")

        if entity == "cases":
            if action == "export_csv":
                return export_cases_csv(sub, ids, fmt=request.POST.get("fmt") or "")
            if action == "status":
                if not _can(request.user, "change"):
                    from django.core.exceptions import PermissionDenied

                    raise PermissionDenied
                status = request.POST.get("status", "")
                n = bulk_set_case_status(sub, ids, status, user=request.user)
                messages.success(request, f"Обновлено дел: {n}, очередь пересчитана")
            elif action == "assign":
                if not _can(request.user, "change"):
                    from django.core.exceptions import PermissionDenied

                    raise PermissionDenied
                raw = request.POST.get("assignee", "").strip()
                user_id = int(raw) if raw.isdigit() else None
                n = bulk_set_case_assignee(sub, ids, user_id)
                messages.success(request, f"Назначено дел: {n}")
            return redirect(request.POST.get("next") or "uzhv-cases")

        if entity == "appeals":
            if action == "export_csv":
                return export_appeals_csv(sub, ids, fmt=request.POST.get("fmt") or "")
            if action == "status":
                if not user_can(request.user, "M24", "change"):
                    from django.core.exceptions import PermissionDenied

                    raise PermissionDenied
                status = request.POST.get("status", "")
                n = bulk_set_appeal_status(sub, ids, status, user=request.user)
                messages.success(request, f"Обновлено обращений: {n}")
            elif action == "assign":
                if not user_can(request.user, "M24", "change"):
                    from django.core.exceptions import PermissionDenied

                    raise PermissionDenied
                raw = request.POST.get("assignee", "").strip()
                user_id = int(raw) if raw.isdigit() else None
                n = bulk_set_appeal_assignee(sub, ids, user_id)
                messages.success(request, f"Назначено обращений: {n}")
            return redirect(request.POST.get("next") or "uzhv-appeals")

        if entity == "inspections":
            if action == "export_csv":
                return export_inspections_csv(sub, ids, fmt=request.POST.get("fmt") or "")
            if action == "status":
                if not _can(request.user, "change"):
                    from django.core.exceptions import PermissionDenied

                    raise PermissionDenied
                status = request.POST.get("status", "")
                n = bulk_set_inspection_status(sub, ids, status)
                messages.success(request, f"Обновлено проверок: {n}")
            return redirect(request.POST.get("next") or "uzhv-inspections")

        if entity == "interagency":
            if action == "export_csv":
                return export_interagency_csv(sub, ids, fmt=request.POST.get("fmt") or "")
            if action == "status":
                if not _can(request.user, "change"):
                    from django.core.exceptions import PermissionDenied

                    raise PermissionDenied
                status = request.POST.get("status", "")
                n = bulk_set_interagency_status(sub, ids, status)
                messages.success(request, f"Обновлено запросов: {n}")
            return redirect(request.POST.get("next") or "uzhv-interagency")

        if entity == "contracts":
            if action == "export_csv":
                return export_contracts_csv(sub, ids, fmt=request.POST.get("fmt") or "")
            if action == "close":
                if not _can(request.user, "change"):
                    from django.core.exceptions import PermissionDenied

                    raise PermissionDenied
                n = bulk_close_contracts(sub, ids)
                messages.success(request, f"Закрыто договоров: {n}")
            return redirect(request.POST.get("next") or "uzhv-contracts")

        if entity == "prescriptions":
            if action == "export_csv":
                return export_prescriptions_csv(sub, ids, fmt=request.POST.get("fmt") or "")
            if action == "status":
                if not _can(request.user, "change"):
                    from django.core.exceptions import PermissionDenied

                    raise PermissionDenied
                status = request.POST.get("status", "")
                n = bulk_set_prescription_status(sub, ids, status)
                messages.success(request, f"Обновлено предписаний: {n}")
            return redirect(request.POST.get("next") or "uzhv-prescriptions")

        if entity == "court_cases":
            if action == "export_csv":
                return export_court_cases_csv(sub, ids, fmt=request.POST.get("fmt") or "")
            if action == "status":
                if not _can(request.user, "change"):
                    from django.core.exceptions import PermissionDenied

                    raise PermissionDenied
                status = request.POST.get("status", "")
                n = bulk_set_court_case_status(sub, ids, status)
                messages.success(request, f"Обновлено судебных дел: {n}")
            return redirect(request.POST.get("next") or "uzhv-court-cases")

        if entity == "citizens":
            if action == "export_csv":
                return export_citizens_csv(sub, ids, user=request.user, fmt=request.POST.get("fmt") or "")
            return redirect(request.POST.get("next") or "uzhv-citizens")

        if entity == "young_families":
            if action == "export_csv":
                return export_young_families_csv(sub, ids, fmt=request.POST.get("fmt") or "")
            if action == "meets_criteria":
                if not _can(request.user, "change"):
                    from django.core.exceptions import PermissionDenied

                    raise PermissionDenied
                meets = request.POST.get("meets") == "1"
                n = bulk_set_young_family_meets_criteria(sub, ids, meets=meets)
                label = "соответствуют" if meets else "не соответствуют"
                messages.success(request, f"Обновлено записей ({label}): {n}")
            if action == "program":
                if not _can(request.user, "change"):
                    from django.core.exceptions import PermissionDenied

                    raise PermissionDenied
                program = request.POST.get("program", "")
                n = bulk_set_young_family_program(sub, ids, program)
                messages.success(request, f"Обновлено программ: {n}")
            return redirect(request.POST.get("next") or "uzhv-young-families")

        if entity == "orphans":
            if action == "export_csv":
                return export_orphans_csv(sub, ids, fmt=request.POST.get("fmt") or "")
            if action == "status":
                if not _can(request.user, "change"):
                    from django.core.exceptions import PermissionDenied

                    raise PermissionDenied
                status = request.POST.get("status", "")
                n = bulk_set_orphan_housing_status(sub, ids, status)
                messages.success(request, f"Обновлено записей: {n}")
            return redirect(request.POST.get("next") or "uzhv-orphans")

        if entity == "admin_protocols":
            if action == "export_csv":
                return export_admin_protocols_csv(sub, ids, fmt=request.POST.get("fmt") or "")
            if action == "status":
                if not _can(request.user, "change"):
                    from django.core.exceptions import PermissionDenied

                    raise PermissionDenied
                status = request.POST.get("status", "")
                n = bulk_set_admin_protocol_status(sub, ids, status)
                messages.success(request, f"Обновлено протоколов: {n}")
            return redirect(request.POST.get("next") or "uzhv-admin-protocols")

        messages.error(request, "Неизвестная операция")
        return redirect(request.POST.get("next") or "uzhv-hub")

__all__ = [
    'UzhvBulkActionView',
]
