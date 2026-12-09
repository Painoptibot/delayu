"""Чат ИРГИГ: ответы только по договорам КРТ контура архитектуры края."""

from __future__ import annotations

from typing import Any

from delayu.models_irgig import IrgigKrtContract
from delayu.services.irgig_contracts import card_context, summary

CHAT_SESSION_KEY = "arch_ai_chat_messages"
CONTEXT_SESSION_KEY = "arch_ai_chat_context"
MAX_HISTORY = 40

ROLE_IRGIG = "irgig"
ROLE_DEPT = "dept"
ROLE_LABELS = {
    ROLE_IRGIG: "Сотрудник ИРГИГ",
    ROLE_DEPT: "Департамент архитектуры",
}
ROLE_HINTS = {
    ROLE_IRGIG: "Шаги института: записка, свод, замечания, график к договору.",
    ROLE_DEPT: "Контроль сроков: где нет договора и где горит 70 дней или ДПТ.",
}

STARTERS = (
    "Сколько договоров и сколько из них просрочено?",
    "Какой шаг и срок у выбранного договора?",
    "Что сейчас должен сделать институт?",
    "Что по этому договору видно департаменту?",
    "Какие документы уже есть в карточке?",
)


def normalize_role(raw: str | None, membership=None) -> str:
    value = (raw or "").strip()
    if value in ROLE_LABELS:
        return value
    if membership is not None and getattr(membership.role, "code", "") == "arch_dept":
        return ROLE_DEPT
    return ROLE_IRGIG


def get_chat_messages(session) -> list[dict[str, Any]]:
    raw = session.get(CHAT_SESSION_KEY) or []
    out = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = (item.get("content") or "").strip()
        if role in {"user", "assistant"} and content:
            out.append({
                "role": role,
                "content": content[:8000],
                "grounding": item.get("grounding") or "",
                "time": item.get("time") or "",
            })
    return out[-MAX_HISTORY:]


def clear_chat_messages(session) -> None:
    session.pop(CHAT_SESSION_KEY, None)
    session.modified = True


def append_chat_message(session, *, role: str, content: str, grounding: str = "") -> dict[str, Any]:
    from django.utils import timezone

    stamp = timezone.localtime(timezone.now())
    row = {
        "role": role,
        "content": (content or "").strip()[:8000],
        "grounding": grounding,
        "time": stamp.strftime("%H:%M"),
    }
    messages = get_chat_messages(session)
    messages.append(row)
    session[CHAT_SESSION_KEY] = messages[-MAX_HISTORY:]
    session.modified = True
    return row


def contract_snapshot(contract: IrgigKrtContract) -> dict[str, Any]:
    card = card_context(contract)
    return {
        "id": contract.pk,
        "number": contract.number,
        "title": contract.title,
        "municipality": contract.municipality,
        "holder": contract.holder,
        "stage": contract.get_stage_display(),
        "risk": contract.get_risk_display(),
        "term": contract.term_label,
        "signed": card["signed"],
        "area": card["area"],
        "housing": card["housing"],
        "residents": card["residents"],
        "green": card["green"],
        "obligations": contract.obligations,
        "irgig_task": contract.irgig_task,
        "dept_note": contract.dept_note,
        "documents": card["documents"],
    }


def portfolio_snapshot(subsystem) -> dict[str, Any]:
    rows = IrgigKrtContract.objects.filter(subsystem=subsystem)
    stats = summary(rows)
    late = [
        f"{row.number} {row.title} ({row.term_label})"
        for row in rows.filter(risk=IrgigKrtContract.Risk.LATE).order_by("number")
    ]
    return {
        "total": stats["total"],
        "before": stats["before"],
        "signed": stats["signed"],
        "late": stats["late"],
        "soon": stats["soon"],
        "dpt": stats["dpt"],
        "area": stats["area"],
        "housing": stats["housing"],
        "residents": stats["residents"],
        "green": stats["green"],
        "late_items": late,
    }


def build_context(*, subsystem, contract, role: str) -> dict[str, Any]:
    portfolio = portfolio_snapshot(subsystem)
    selected = contract_snapshot(contract) if contract else None
    return {
        "demo_role": role,
        "demo_role_label": ROLE_LABELS[role],
        "contract": selected,
        "portfolio": portfolio,
    }


def context_strip(context: dict | None) -> str:
    context = context or {}
    contract = context.get("contract") or {}
    portfolio = context.get("portfolio") or {}
    bits = [context.get("demo_role_label") or ""]
    if contract:
        bits.append(f"{contract.get('number')} {contract.get('title')}")
        bits.append(contract.get("stage") or "")
        bits.append(contract.get("term") or "")
    elif portfolio:
        bits.append(f"договоров {portfolio.get('total', 0)}")
        bits.append(f"просрочка {portfolio.get('late', 0)}")
    return " · ".join(bit for bit in bits if bit)


def _refuse_names(text: str) -> str | None:
    q = text.lower()
    if any(word in q for word in ("зовут", "фамили", "директор", "руководитель института", "кто подписал")):
        return (
            "В карточке договора нет фамилий сотрудников. "
            "Не буду называть имя, которого нет в контуре."
        )
    return None


def _answer(context: dict, text: str) -> str:
    refused = _refuse_names(text)
    if refused:
        return refused
    q = text.lower()
    contract = context.get("contract") or {}
    portfolio = context.get("portfolio") or {}
    role = context.get("demo_role")

    if any(word in q for word in ("фгис", "слой", "карт")):
        return (
            "Слой ФГИС ТП открыт в разделе «ФГИС ТП» этого контура. "
            "В карточке договора границы слоя отдельно не хранятся."
        )

    if any(word in q for word in ("сколько", "сводк", "всего")):
        return (
            f"В учебном списке {portfolio.get('total', 0)} договоров. "
            f"Без договора: {portfolio.get('before', 0)}. "
            f"Договор заключён: {portfolio.get('signed', 0)}. "
            f"Просрочка: {portfolio.get('late', 0)}. "
            f"На ДПТ: {portfolio.get('dpt', 0)}. "
            f"Площадь {portfolio.get('area', '0')} га, жильё {portfolio.get('housing', '0')} м², "
            f"жители {portfolio.get('residents', '0')}."
        )

    if "просроч" in q:
        items = portfolio.get("late_items") or []
        if not items:
            return "Просроченных договоров в списке нет."
        return "Просрочены:\n" + "\n".join(f"— {item}" for item in items)

    if not contract:
        return "Выберите договор слева и нажмите «Применить контекст». По всему списку могу ответить на «сколько» и «какие просрочены»."

    if any(word in q for word in ("документ", "запис", "свод", "протокол")):
        lines = [
            f"— {item['title']}: {'есть' if item['ready'] else 'ещё нет'}"
            for item in contract.get("documents") or []
        ]
        return f"Документы {contract.get('number')}:\n" + "\n".join(lines)

    if any(word in q for word in ("институт", "иргиг", "сделать", "задач")) or (
        role == ROLE_IRGIG and "что" in q
    ):
        return f"Шаг института по {contract.get('number')}: {contract.get('irgig_task') or 'не указан'}."

    if "департамент" in q or (role == ROLE_DEPT and any(word in q for word in ("видно", "контроль", "что"))):
        return f"Для департамента по {contract.get('number')}: {contract.get('dept_note') or 'отметки нет'}."

    if any(word in q for word in ("срок", "шаг", "стади", "где")):
        return (
            f"{contract.get('number')} «{contract.get('title')}», {contract.get('municipality')}. "
            f"Шаг: {contract.get('stage')}. Срок: {contract.get('term')}. "
            f"Дата договора: {contract.get('signed')}."
        )

    if any(word in q for word in ("площад", "га", "жил", "жител", "озелен", "обязат")):
        return (
            f"{contract.get('number')}: площадь {contract.get('area')} га, "
            f"жильё {contract.get('housing')} м², жители {contract.get('residents')}, "
            f"озеленение {contract.get('green')} га. "
            f"Обязательства: {contract.get('obligations') or 'не указаны'}."
        )

    return (
        f"По карточке {contract.get('number')} вижу шаг «{contract.get('stage')}», "
        f"срок «{contract.get('term')}», задачу института «{contract.get('irgig_task')}». "
        "Спросите срок, документы, цифры или что делать институту. Чего нет в карточке, не достраиваю."
    )


def reply_to_user_message(*, request, context: dict, user_text: str) -> dict[str, Any]:
    text = (user_text or "").strip()
    if not text:
        raise ValueError("Пустое сообщение")
    append_chat_message(request.session, role="user", content=text)
    answer = _answer(context, text)
    grounding = "refuse" if "не буду" in answer.lower() else "card"
    row = append_chat_message(request.session, role="assistant", content=answer, grounding=grounding)
    return {
        "reply": answer,
        "grounding": grounding,
        "provenance_label": "Ответ по данным контура" if grounding == "card" else "Нет таких данных",
        "time": row["time"],
        "messages": get_chat_messages(request.session),
        "context_strip": context_strip(context),
    }
