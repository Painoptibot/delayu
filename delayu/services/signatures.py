"""#37 — запросы на подписание КЭП."""
from django.utils import timezone

from delayu.models import SignatureRequest
from delayu.services.documents import sign_document


def create_signature_request(*, document, requester, provider: str = "mock") -> SignatureRequest:
    return SignatureRequest.objects.create(
        document=document,
        requester=requester,
        provider=provider,
        status=SignatureRequest.Status.PENDING,
        meta={"document_title": document.title},
    )


def send_to_signing(req: SignatureRequest) -> SignatureRequest:
    """Отправка в КЭП. Статус «отправлено» ставится только после ответа провайдера."""
    from delayu.models import SignaturePolicy
    from delayu.services.kep_adapter import dispatch

    policy, _ = SignaturePolicy.objects.get_or_create(subsystem=req.document.subsystem)
    if policy.mode != SignaturePolicy.Mode.KEP:
        raise ValueError("КЭП в этом контуре не подключена.")
    if req.document.is_signed:
        req.status = SignatureRequest.Status.REJECTED
        req.error_text = "Документ уже подписан"
        req.completed_at = timezone.now()
        req.save()
        return req
    dispatch(req)
    req.status = SignatureRequest.Status.SENT
    req.provider = "kep"
    req.save()
    return req


def complete_signature(req: SignatureRequest, *, user) -> SignatureRequest:
    from delayu.services.kep_adapter import is_confirmed

    try:
        send_to_signing(req)
        if not is_confirmed(req):
            raise ValueError("КЭП ещё не подтвердила подпись.")
        sign_document(req.document, user, method="kep")
        req.status = SignatureRequest.Status.SIGNED
        req.error_text = ""
        req.completed_at = timezone.now()
        req.meta = {**(req.meta or {}), "signed_via": "kep"}
        req.save()
    except ValueError as exc:
        if req.status == SignatureRequest.Status.SENT and "не подтвердила" in str(exc):
            req.error_text = str(exc)
            req.save(update_fields=["error_text"])
            return req
        req.status = SignatureRequest.Status.FAILED
        req.error_text = str(exc)
        req.completed_at = timezone.now()
        req.save()
    return req
