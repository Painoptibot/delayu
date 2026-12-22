"""Почта контура: направление претензий и уведомлений об изменении платы на адрес арендатора."""

from __future__ import annotations

from django.utils import timezone

from delayu.models_property_claims import Claim
from delayu.services import property_claims, property_reports
from delayu.services.mail import send_mail_message

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class MailError(ValueError):
    pass


def _address(subject) -> str:
    email = (subject.email or "").strip()
    if not email:
        raise MailError(f"У контрагента «{subject}» не указана электронная почта")
    return email


def send_claim(claim: Claim, *, user=None) -> str:
    """Отправляет претензию вложением DOCX; проект претензии отмечается направленным по почте."""
    if claim.status not in (Claim.Status.DRAFT, Claim.Status.SENT):
        raise MailError("По почте направляется проект или уже направленная претензия")
    to = _address(claim.tenant)
    subject = f"{claim} по договору № {claim.contract.number}"
    body = (f"Направляем {str(claim).lower()} о погашении задолженности по договору № {claim.contract.number} "
            f"от {claim.contract.signed_at:%d.%m.%Y}.\nСумма требования: {claim.total} руб.\n"
            f"Срок исполнения — {claim.due_days} дней со дня получения.\n\nДокумент во вложении.")
    ok, error = send_mail_message(
        subsystem=claim.subsystem, to_addrs=[to], subject=subject, body=body, event_code="property_claim",
        attachments=[(f"Претензия_{claim.number}.docx".replace("/", "-"), property_claims.claim_docx(claim), DOCX)],
    )
    if not ok:
        raise MailError(error)
    property_claims.mark_sent(claim, sent_at=timezone.localdate(), tracking=f"e-mail: {to}"[:32],
                              delivery=Claim.Delivery.EMAIL)
    return to


def send_rent_notices(subsystem, start, end) -> dict:
    """Рассылает уведомления об изменении платы за период; без адреса — в список «не отправлено»."""
    result = {"sent": [], "failed": []}
    for change in property_reports.rent_changes(subsystem, start, end):
        contract = change["contract"]
        try:
            to = _address(contract.tenant)
        except MailError as exc:
            result["failed"].append(f"{contract.number}: {exc}")
            continue
        ok, error = send_mail_message(
            subsystem=subsystem, to_addrs=[to], event_code="property_rent_notice",
            subject=f"Уведомление об изменении арендной платы по договору № {contract.number}",
            body=(f"Уведомляем об изменении размера платы по договору № {contract.number} "
                  f"от {contract.signed_at:%d.%m.%Y} с {change['effective_from']:%d.%m.%Y}.\n"
                  "Уведомление с расчётом — во вложении."),
            attachments=[(f"Уведомление_{contract.number}_{change['effective_from']:%Y%m%d}.docx".replace("/", "-"),
                          property_reports.rent_notice_docx(subsystem, change), DOCX)],
        )
        if ok:
            result["sent"].append(f"{contract.number} → {to}")
        else:
            result["failed"].append(f"{contract.number}: {error}")
    return result
