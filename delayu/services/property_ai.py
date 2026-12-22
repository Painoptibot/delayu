"""ИИ-помощник контура «АИС Имущество».

Модель (OpenAI-совместимый сервер: локальный Ollama с Qwen или облако) вызывается только через ai_gateway:
лимиты, маскирование ПДн и журнал AiRequestLog. Каждая функция сначала считает всё правилами по данным
контура, модель лишь выбирает из готовых вариантов или пишет текст по переданным фактам. Без модели
функции работают в автономном режиме на правилах.
"""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

import httpx
from django.conf import settings
from django.db.models import Q, Sum
from django.urls import reverse
from django.utils import timezone

from delayu.models_property import PropertyObject, PropertySubject
from delayu.models_property_contracts import LeaseContract, PropertyAccrual
from delayu.services import ai_gateway

TIMEOUT = 120.0
DEPARTMENT = "Департамент муниципальной собственности и городских земель администрации МО г. Краснодар"
MAX_TEXT = 12000
ZERO = Decimal(0)
LIVE = ("active", "expired")


class AiUnavailable(Exception):
    pass


# --- клиент модели -------------------------------------------------------------------------------

def _models() -> list[str]:
    out = []
    for name in (getattr(settings, "DELAYU_LLM_MODEL_DEMO", ""), getattr(settings, "DELAYU_LLM_MODEL", "")):
        if name and name not in out:
            out.append(name)
    return out


def configured() -> bool:
    from delayu.services.invest_ai_chat import llm_configured

    return llm_configured() and bool(_models())


def status(subsystem) -> dict:
    from delayu.services.ai import get_or_create_policy

    policy = get_or_create_policy(subsystem)
    on = configured() and policy.ai_enabled
    return {"online": on, "model": _models()[0] if on else "", "enabled": policy.ai_enabled,
            "label": f"модель {_models()[0]}" if on else "автономный режим (правила, без модели)"}


def ask(subsystem, user, module_code: str, task: str, system: str, prompt: str, *, json_mode: bool = False,
        max_tokens: int = 900) -> tuple[str, str]:
    """Возвращает (ответ, модель). AiUnavailable — модель выключена, не настроена или не ответила."""
    from delayu.services.ai import get_or_create_policy

    if not configured():
        raise AiUnavailable("модель не настроена")
    policy = get_or_create_policy(subsystem)
    mapping = {}
    if not policy.allow_pii:
        prompt, mapping = mask(prompt)
    base = getattr(settings, "DELAYU_LLM_BASE_URL", "").rstrip("/")
    key = getattr(settings, "DELAYU_LLM_API_KEY", "") or "ollama"
    used = {}

    def handler() -> str:
        payload = {"messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                   "temperature": 0.1, "max_tokens": max_tokens}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        last = ""
        with httpx.Client(timeout=TIMEOUT) as client:
            for model in _models():
                try:
                    resp = client.post(f"{base}/chat/completions", json={**payload, "model": model},
                                       headers={"Authorization": f"Bearer {key}"})
                except httpx.HTTPError as exc:
                    last = str(exc)
                    continue
                if resp.status_code >= 400:
                    last = f"HTTP {resp.status_code}"
                    continue
                used["model"] = model
                return (resp.json()["choices"][0]["message"]["content"] or "").strip()
        raise AiUnavailable(last or "модель не ответила")

    try:
        text = ai_gateway.invoke(subsystem, user, module_code, f"[{task}]\n{prompt}", handler,
                                 meta={"contour": "property", "task": task})
    except ai_gateway.AiGatewayError as exc:
        raise AiUnavailable(exc.message) from exc
    except (AiUnavailable, httpx.HTTPError, KeyError, ValueError) as exc:
        raise AiUnavailable(str(exc)[:200]) from exc
    return unmask(text, mapping), used.get("model", "")


MASK_RE = re.compile("|".join(f"(?:{rx.pattern})" for rx in (
    ai_gateway.EMAIL_RE, ai_gateway.SNILS_RE, ai_gateway.PHONE_RE, ai_gateway.PASSPORT_RE)))


def mask(text: str) -> tuple[str, dict]:
    """Заменяет то, что шлюз считает ПДн (почта, телефон, СНИЛС, паспорт — и похожие на них ИНН и суммы),
    на метки [#n]: модель не видит значений, а в ответе они восстанавливаются."""
    seen: dict[str, str] = {}

    def repl(m):
        raw = m.group(0)
        value = raw.rstrip(" \t\r\n-(")
        token = seen.setdefault(value, f"[#{len(seen) + 1}]")
        return token + raw[len(value):]

    masked = MASK_RE.sub(repl, text)
    return masked, {token: value for value, token in seen.items()}


def unmask(text: str, mapping: dict) -> str:
    for token, value in mapping.items():
        text = text.replace(token, value)
    return text


def parse_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not match:
        return {}
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _dec(value) -> Decimal | None:
    try:
        return Decimal(str(value).replace(" ", "").replace("\xa0", "").replace(",", "."))
    except (InvalidOperation, ValueError):
        return None


def money(value) -> str:
    return f"{Decimal(value or 0):,.2f}".replace(",", " ").replace(".", ",")


# --- текст из файла ------------------------------------------------------------------------------

def file_text(upload) -> str:
    name = (getattr(upload, "name", "") or "").lower()
    content = upload.read()
    if name.endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content))
        return "\n".join((page.extract_text() or "") for page in reader.pages)[:MAX_TEXT * 4]
    if name.endswith(".docx"):
        import docx

        doc = docx.Document(io.BytesIO(content))
        parts = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            parts.extend(" | ".join(c.text for c in row.cells) for row in table.rows)
        return "\n".join(parts)
    for enc in ("utf-8", "cp1251"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", "ignore")


# --- 1. разноска платежей ----------------------------------------------------------------------

def _norm(text: str) -> str:
    return re.sub(r"[\s№N#]+", "", (text or "").upper())


def _name_core(name: str) -> str:
    name = re.sub(r"\b(ООО|ОАО|ЗАО|ПАО|АО|ИП|МУП|МБУ|МКУ|МАУ|ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ|"
                  r"ИНДИВИДУАЛЬНЫЙ ПРЕДПРИНИМАТЕЛЬ)\b", " ", (name or "").upper())
    return " ".join(re.sub(r"[^\wЁА-Я]+", " ", name).split())


def payment_candidates(payment, limit: int = 5) -> list[dict]:
    """Договоры, к которым может относиться платёж, с баллами и объяснением каждого признака."""
    from delayu.services.property_debt import contract_balance

    subsystem = payment.subsystem
    live = LeaseContract.objects.filter(subsystem=subsystem, status__in=LIVE).select_related("tenant")
    purpose = _norm(payment.purpose)
    tokens = {t for t in re.findall(r"[0-9A-ZА-Я][0-9A-ZА-Я/\-.]{0,30}", (payment.purpose or "").upper()) if any(ch.isdigit() for ch in t)}
    cond = Q(pk__in=[])
    if payment.payer_inn:
        cond |= Q(tenant__inn=payment.payer_inn)
    if tokens:
        cond |= Q(number__in=tokens)
    core = _name_core(payment.payer_name)
    words = sorted((w for w in core.split() if len(w) >= 4), key=len, reverse=True)
    if words:
        cond |= Q(tenant__name__icontains=words[0]) | Q(tenant__short_name__icontains=words[0])
    pool = list(live.filter(cond)[:200])
    if not pool and len(purpose) >= 3:
        pool = [c for c in live[:5000] if _norm(c.number) and _norm(c.number) in purpose][:50]
    today = timezone.localdate()
    rows = []
    for c in pool:
        score, reasons = 0, []
        if payment.payer_inn and c.tenant.inn == payment.payer_inn:
            score += 50
            reasons.append("ИНН плательщика совпадает с ИНН арендатора")
        if _norm(c.number) and _norm(c.number) in purpose:
            score += 40
            reasons.append(f"номер договора {c.number} есть в назначении платежа")
        if core and _name_core(c.tenant.name) and (_name_core(c.tenant.name) in core or core in _name_core(c.tenant.name)):
            score += 20
            reasons.append("наименование плательщика совпадает с арендатором")
        monthly = (PropertyAccrual.objects.filter(contract=c, kind="principal", due_date__lte=today + timedelta(days=31))
                   .order_by("-due_date").values_list("amount", flat=True).first())
        balance = contract_balance(c, today)
        debt = balance["debt"]
        if monthly and payment.amount == monthly:
            score += 25
            reasons.append(f"сумма равна ежемесячному начислению {money(monthly)} руб.")
        elif debt and debt > 0 and payment.amount == debt:
            score += 20
            reasons.append(f"сумма равна задолженности {money(debt)} руб.")
        elif monthly and monthly > 0 and payment.amount % monthly == 0 and payment.amount <= monthly * 12:
            score += 10
            reasons.append(f"сумма кратна начислению за {int(payment.amount / monthly)} мес.")
        if c.status == LeaseContract.Status.ACTIVE:
            score += 5
        if score >= 20:
            rows.append({"contract": c, "score": min(score, 100), "reasons": reasons, "monthly": monthly, "debt": debt})
    rows.sort(key=lambda r: (-r["score"], r["contract"].number))
    return rows[:limit]


def payment_ai_pick(payment, candidates: list[dict], user) -> dict:
    """Модель выбирает один из найденных договоров по назначению платежа или отказывается выбирать."""
    if not candidates:
        return {"choice": None, "reason": "Подходящих договоров не найдено — нужен запрос плательщику.", "model": ""}
    lines = [f"{i}. Договор {r['contract'].number} ({r['contract'].get_kind_display()}), арендатор {r['contract'].tenant.name}, "
             f"ИНН {r['contract'].tenant.inn or '—'}, начисление в месяц {money(r['monthly'])}, долг {money(r['debt'])}; "
             f"признаки: {'; '.join(r['reasons']) or 'нет'}" for i, r in enumerate(candidates, 1)]
    prompt = (f"Платёж: сумма {money(payment.amount)} руб., дата {payment.date:%d.%m.%Y}, плательщик «{payment.payer_name}», "
              f"ИНН {payment.payer_inn or '—'}, назначение: «{payment.purpose}».\n\nВарианты:\n" + "\n".join(lines) +
              '\n\nВерни JSON {"choice": номер варианта или 0, "reason": "одно-два предложения"}. '
              "0 — если уверенно выбрать нельзя.")
    system = ("Ты помощник бухгалтера по арендной плате. Выбираешь договор только из перечисленных вариантов. "
              "Не придумывай договоры и суммы. В пояснении ссылайся только на признаки, перечисленные у варианта. "
              "Отвечай по-русски, только JSON.")
    try:
        text, model = ask(payment.subsystem, user, "P05", "payment_match", system, prompt, json_mode=True, max_tokens=200)
    except AiUnavailable as exc:
        top = candidates[0]
        sure = top["score"] >= 70 and (len(candidates) == 1 or candidates[1]["score"] < top["score"] - 20)
        return {"choice": top if sure else None, "model": "", "offline": str(exc),
                "reason": ("Правила: " + "; ".join(top["reasons"])) if sure else
                "Правила не дают однозначного выбора — проверьте варианты вручную."}
    data = parse_json(text)
    try:
        n = int(data.get("choice") or 0)
    except (TypeError, ValueError):
        n = 0
    choice = candidates[n - 1] if 1 <= n <= len(candidates) else None
    comment = str(data.get("reason") or "").strip()[:500]
    if choice is None:
        return {"choice": None, "reason": comment or "Модель не выбрала договор — проверьте варианты вручную.", "model": model}
    facts = ("; ".join(choice["reasons"]) or "совпадений по правилам нет").rstrip(".")
    reason = f"договор {choice['contract'].number}; подтверждено: {facts}."
    known = set(re.findall(r"\w{4,}", facts.lower()))
    words = re.findall(r"\w{4,}", comment.lower())
    if words and sum(w in known for w in words) < 0.8 * len(words):
        reason += f" Пояснение модели: {comment}"
    return {"choice": choice, "reason": reason, "model": model}


# --- 2. разбор обращения и выписки ЕГРН -------------------------------------------------------

CAD_RE = re.compile(r"\b\d{2}:\d{2}:\d{6,7}:\d{1,10}\b")
INN_RE = re.compile(r"(?<!\d)(?:ИНН[:\s]*)?(\d{10}|\d{12})(?!\d)")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE_RE = re.compile(r"(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}")
CONTRACT_RE = re.compile(r"договор\w*\s+(?:аренды\s+|безвозмездного\s+пользования\s+)?(?:[\w-]+\s+)?№\s*([\w/.\-]+)", re.IGNORECASE)
ORG_RE = re.compile(r"\b(?:ООО|АО|ПАО|ЗАО|МУП|МБУ|МКУ)\s*[«\"][^»\"]{2,80}[»\"]|\bИП\s+[А-ЯЁ][а-яё]+\s+[А-ЯЁ]\.?\s*[А-ЯЁ]?\.?")
KIND_WORDS = (
    ("buyout", ("выкуп", "159-фз", "преимущественн")),
    ("extract", ("выписк",)),
    ("scheme", ("схем",)),
    ("preliminary", ("предварительн",)),
    ("land", ("земельн", "участ")),
    ("lease", ("аренд", "предостав")),
    ("rights_info", ("сведени", "правообладател")),
    ("tenant", ("арендатор", "арендной плат", "акт сверки", "перерасчет", "перерасчёт")),
    ("complaint", ("жалоб", "прошу разобраться")),
)


# Виды с однозначными формулировками: здесь правила надёжнее модели.
RULE_KINDS = {"tenant", "buyout", "extract", "scheme", "preliminary"}


def _kind_by_rules(text: str) -> str:
    low = text.lower()
    if "договор" in low and ("арендн" in low or "сверк" in low):
        return "tenant"
    for code, words in KIND_WORDS:
        if any(w in low for w in words):
            return code
    return "other"


def parse_appeal_rules(text: str) -> dict:
    inns = [m for m in INN_RE.findall(text) if not CAD_RE.search(m)]
    org = ORG_RE.search(text)
    contacts = [*EMAIL_RE.findall(text), *PHONE_RE.findall(text)]
    return {
        "kind": _kind_by_rules(text),
        "applicant_name": org.group(0).strip() if org else "",
        "inn": inns[0] if inns else "",
        "applicant_contact": ", ".join(dict.fromkeys(c.strip() for c in contacts))[:255],
        "cadastral_number": (CAD_RE.findall(text) or [""])[0],
        "contract_number": (CONTRACT_RE.findall(text) or [""])[0].rstrip("."),
        "summary": " ".join(text.split())[:1500],
    }


def parse_appeal(subsystem, user, text: str) -> dict:
    """Черновик карточки обращения: номера и контакты — правилами, вид и краткое содержание — моделью."""
    from delayu.models_property_requests import PropertyAppeal

    text = (text or "").strip()[:MAX_TEXT]
    data = parse_appeal_rules(text)
    data.update(model="", offline="", found=[])
    kinds = dict(PropertyAppeal.Kind.choices)
    system = ("Ты регистратор обращений в департаменте муниципальной собственности. Определи вид обращения из списка "
              "и кратко изложи суть в 2–3 предложениях официальным стилем. Не добавляй фактов, которых нет в тексте. "
              "Отвечай по-русски, только JSON.")
    prompt = ("Виды: " + "; ".join(f"{k} — {v}" for k, v in kinds.items()) +
              f"\n\nТекст обращения:\n{text}\n\n"
              'Верни JSON {"kind": "код вида", "applicant_name": "заявитель как в тексте или пусто", "summary": "суть"}')
    try:
        answer, model = ask(subsystem, user, "P16", "appeal_parse", system, prompt, json_mode=True, max_tokens=400)
        got = parse_json(answer)
        if got.get("kind") in kinds and data["kind"] not in RULE_KINDS:
            data["kind"] = got["kind"]
        if not data["applicant_name"] and str(got.get("applicant_name") or "").strip():
            data["applicant_name"] = str(got["applicant_name"]).strip()[:512]
        if str(got.get("summary") or "").strip():
            data["summary"] = str(got["summary"]).strip()[:1500]
        data["model"] = model
    except AiUnavailable as exc:
        data["offline"] = str(exc)
    if data["inn"]:
        subject = PropertySubject.objects.filter(subsystem=subsystem, inn=data["inn"]).first()
        if subject:
            data["applicant"] = subject.pk
            data["found"].append(f"заявитель в справочнике: {subject.name}")
    if data["cadastral_number"]:
        obj = PropertyObject.objects.filter(subsystem=subsystem, cadastral_number=data["cadastral_number"]).first()
        if obj:
            data["object"] = obj.reg_number
            data["found"].append(f"объект реестра {obj.reg_number} {obj.name}")
    if data["contract_number"]:
        if LeaseContract.objects.filter(subsystem=subsystem, number=data["contract_number"]).exists():
            data["found"].append(f"договор № {data['contract_number']}")
        else:
            data["found"].append(f"договор № {data['contract_number']} в контуре не найден — номер не подставлен")
            data["contract_number"] = ""
    data["kind_label"] = kinds.get(data["kind"], "")
    return data


EGRN_PATTERNS = {
    "cad_number": re.compile(r"Кадастровый номер[:\s]*(\d{2}:\d{2}:\d{6,7}:\d{1,10})", re.IGNORECASE),
    "area": re.compile(r"Площадь(?:,\s*(?:м2|м²|кв\.?\s*м))?[:\s]*([\d\s]+[.,]?\d*)", re.IGNORECASE),
    "cadastral_value": re.compile(r"Кадастровая стоимость(?:,\s*руб\.?)?[:\s]*([\d\s\xa0]+[.,]\d{2})", re.IGNORECASE),
    "address": re.compile(r"(?:Местоположение|Адрес)[:\s]*(.+)", re.IGNORECASE),
    "purpose": re.compile(r"(?:Назначение|Вид разрешенного использования|Вид разрешённого использования)[:\s]*(.+)", re.IGNORECASE),
}
RIGHT_RE = re.compile(r"(Собственность|Оперативное управление|Хозяйственное ведение|Постоянное \(бессрочное\) пользование|"
                      r"Аренда)[,\s]*№\s*([\d:/\-]+)\s*от\s*(\d{2}\.\d{2}\.\d{4})", re.IGNORECASE)


def parse_egrn_text(text: str) -> dict:
    data = {"rights": [], "encumbrances": []}
    for code, rx in EGRN_PATTERNS.items():
        m = rx.search(text)
        if not m:
            continue
        value = m.group(1).strip()
        if code in ("area", "cadastral_value"):
            num = _dec(value)
            value = format(num.quantize(Decimal("0.01")), "f") if num is not None else ""
        data[code] = value[:1024]
    for kind, number, day in RIGHT_RE.findall(text):
        d, mth, y = day.split(".")
        data["rights"].append({"type": kind, "number": number, "date": f"{y}-{mth}-{d}", "holder": "", "inn": ""})
    return data


def egrn_pdf_check(obj: PropertyObject, upload, user) -> dict:
    """Сверка карточки с выпиской ЕГРН в PDF: те же правила сравнения, что для ответа СМЭВ."""
    from delayu.services.property_egrn import compare

    text = file_text(upload)
    data = parse_egrn_text(text)
    result = {"data": data, "model": "", "offline": "", "chars": len(text)}
    missing = [k for k in ("cad_number", "area", "cadastral_value") if not data.get(k)]
    if missing and text.strip():
        system = ("Ты извлекаешь сведения из выписки ЕГРН. Возвращай только значения, которые есть в тексте, "
                  "без пересчёта. Числа — с точкой, без пробелов. Только JSON.")
        prompt = (f"Текст выписки:\n{text[:MAX_TEXT]}\n\n"
                  'Верни JSON {"cad_number": "", "area": "", "cadastral_value": "", "address": "", "purpose": ""}')
        try:
            answer, model = ask(obj.subsystem, user, "P01", "egrn_pdf", system, prompt, json_mode=True, max_tokens=400)
            got = parse_json(answer)
            for k in missing:
                v = str(got.get(k) or "").strip()
                if k in ("area", "cadastral_value"):
                    num = _dec(v)
                    v = format(num.quantize(Decimal("0.01")), "f") if num is not None and num > 0 else ""
                elif k == "cad_number" and not CAD_RE.fullmatch(v):
                    v = ""
                if v and (k != "cad_number" or v in text):
                    data[k] = v
            result["model"] = model
        except AiUnavailable as exc:
            result["offline"] = str(exc)
    result["diff"] = compare(obj, data) if any(data.get(k) for k in ("cad_number", "area", "cadastral_value")) else []
    result["recognized"] = bool(data.get("cad_number") or data.get("area"))
    return result


# --- 3. черновики документов ------------------------------------------------------------------

@dataclass
class Draft:
    kind: str
    title: str
    facts: list[tuple[str, str]]
    text: str = ""
    model: str = ""
    offline: str = ""
    back_url: str = ""
    file_name: str = "chernovik.docx"
    extra: dict = field(default_factory=dict)


def _appeal_facts(appeal) -> list[tuple[str, str]]:
    from delayu.services.property_debt import contract_balance

    facts = [("Обращение", f"№ {appeal.number} от {appeal.received_at:%d.%m.%Y}, {appeal.get_kind_display()}"),
             ("Заявитель", appeal.applicant_display), ("Содержание", appeal.summary),
             ("Срок ответа", f"{appeal.deadline:%d.%m.%Y}")]
    obj = appeal.object
    if obj:
        facts.append(("Объект", (f"реестровый № {obj.reg_number}, {obj.name}, {obj.address or 'адрес не указан'}"
                               f"{', кадастровый № ' + obj.cadastral_number if obj.cadastral_number else ''}")))
        facts.append(("Статус объекта", ("в казне" if obj.in_treasury else f"правообладатель: {obj.holder or 'не указан'}")
                      + ("" if obj.status == "active" else ", исключён из реестра")))
    elif appeal.cadastral_number:
        facts.append(("Кадастровый номер", f"{appeal.cadastral_number} (в реестре муниципального имущества не найден)"))
    if appeal.contract:
        c = appeal.contract
        bal = contract_balance(c, timezone.localdate())
        facts.append(("Договор", f"№ {c.number} от {c.signed_at:%d.%m.%Y}, {c.get_kind_display()}, {c.get_status_display().lower()}"))
        facts.append(("Расчёты по договору", f"задолженность {money(bal['debt'])} руб., пени {money(bal['penalty_debt'])} руб."))
    return facts


def _claim_facts(claim) -> list[tuple[str, str]]:
    c = claim.contract
    return [("Претензия", f"№ {claim.number} от {claim.date:%d.%m.%Y}"),
            ("Кредитор", DEPARTMENT),
            ("Должник", f"{claim.tenant.name}, ИНН {claim.tenant.inn or '—'}"),
            ("Договор", f"№ {c.number} от {c.signed_at:%d.%m.%Y}, {c.get_kind_display()}"),
            ("Задолженность на дату", (f"{claim.on_date:%d.%m.%Y}: основной долг {money(claim.debt)} руб., "
                                      f"пени {money(claim.penalty)} руб., всего {money(claim.total)} руб.")),
            ("Просрочка с", f"{claim.overdue_since:%d.%m.%Y}" if claim.overdue_since else "—"),
            ("Срок добровольного исполнения", f"{claim.due_days} дн., до {claim.due_date:%d.%m.%Y}")]


def _lawsuit_facts(suit) -> list[tuple[str, str]]:
    c = suit.contract
    facts = [("Истец", DEPARTMENT),
             ("Ответчик", f"{suit.defendant.name}, ИНН {suit.defendant.inn or '—'}"),
             ("Суд", f"{suit.court_name} ({suit.get_court_kind_display().lower()}), {suit.get_procedure_display().lower()}"),
             ("Договор", f"№ {c.number} от {c.signed_at:%d.%m.%Y}, {c.get_kind_display()}"),
             ("Требования на дату", f"{suit.on_date:%d.%m.%Y}: основной долг {money(suit.debt)} руб., пени {money(suit.penalty)} руб."
                                    + (f", иное {money(suit.other)} руб." if suit.other else "")),
             ("Цена иска", f"{money(suit.price)} руб."),
             ("Госпошлина", "истец освобождён (пп. 1.1 п. 1 ст. 333.37 НК РФ)" if suit.duty_exempt
              else f"{money(suit.state_duty)} руб."),
             ("Пени по день оплаты", "требуются" if suit.penalty_until_paid else "не требуются")]
    if suit.claim_id:
        cl = suit.claim
        facts.append(("Досудебный порядок", (f"претензия № {cl.number} от {cl.date:%d.%m.%Y}, срок исполнения до "
                                            f"{cl.due_date:%d.%m.%Y}, статус: {cl.get_status_display().lower()}")))
    return facts


DRAFT_KINDS = {
    "appeal": ("Ответ на обращение", "P16",
               ("Подготовь проект ответа заявителю от имени департамента: обращение к заявителю, суть ответа по фактам, "
               "при нехватке сведений — что заявителю нужно представить. Не указывай решений, которых нет в фактах.")),
    "claim": ("Текст претензии", "P06",
              ("Подготовь текст претензии арендатору: основание (договор), сумма долга и пени, срок добровольной оплаты, "
              "предупреждение об обращении в суд и взыскании пени по день оплаты.")),
    "lawsuit": ("Исковое заявление (проект)", "P06",
                ("Подготовь проект искового заявления о взыскании задолженности по арендной плате и пени: шапка (суд, "
                "истец, ответчик, цена иска), обстоятельства, соблюдение досудебного порядка, нормы ст. 309, 310, 330, "
                "614 ГК РФ, просительная часть, перечень приложений.")),
}


def build_draft(kind: str, obj, *, user=None, generate: bool = False) -> Draft:
    title, module, task = DRAFT_KINDS[kind]
    if kind == "appeal":
        facts, back = _appeal_facts(obj), reverse("property-appeal-detail", args=[obj.pk])
        name = f"Otvet_{obj.number}.docx"
    elif kind == "claim":
        facts, back = _claim_facts(obj), reverse("property-claim-detail", args=[obj.pk])
        name = f"Pretenziya_{obj.number}.docx"
    else:
        facts, back = _lawsuit_facts(obj), reverse("property-lawsuit-detail", args=[obj.pk])
        name = f"Isk_{obj.number}.docx"
    draft = Draft(kind, title, facts, back_url=back, file_name=re.sub(r"[^\w.\-]", "_", name))
    if not generate:
        return draft
    fact_text = "\n".join(f"- {k}: {v}" for k, v in facts)
    system = ("Ты юрист департамента муниципальной собственности г. Краснодара. Пиши по-русски, официально-деловым "
              "стилем, без вводных фраз. Используй только переданные факты; суммы, даты и номера переноси точно. "
              "Недостающие сведения обозначай в квадратных скобках, например [дата]. Без markdown.")
    try:
        draft.text, draft.model = ask(obj.subsystem, user, module, f"draft_{kind}", system,
                                      f"{task}\n\nФакты:\n{fact_text}", max_tokens=1600)
    except AiUnavailable as exc:
        draft.offline = str(exc)
        draft.text = _offline_draft(kind, facts)
    return draft


def _offline_draft(kind: str, facts: list[tuple[str, str]]) -> str:
    f = dict(facts)
    if kind == "appeal":
        return (f"{f.get('Заявитель', '[заявитель]')}\n\nНа Ваше обращение {f.get('Обращение', '')} сообщаем следующее.\n\n"
                + (f"{f['Объект']}; {f.get('Статус объекта', '')}.\n" if "Объект" in f else "")
                + (f"По договору {f['Договор']}: {f.get('Расчёты по договору', '')}.\n" if "Договор" in f else "")
                + "\n[Изложите ответ по существу обращения.]\n\nДиректор департамента [ФИО]")
    if kind == "claim":
        return (f"ПРЕТЕНЗИЯ\n\n{f.get('Должник', '')}\n\nПо договору {f.get('Договор', '')} образовалась задолженность. "
                f"{f.get('Задолженность на дату', '')}. Просрочка с {f.get('Просрочка с', '—')}.\n\n"
                f"Предлагаем погасить задолженность в срок: {f.get('Срок добровольного исполнения', '')}. "
                "В противном случае департамент обратится в суд с требованием о взыскании долга и пени по день "
                "фактической оплаты.\n\nДиректор департамента [ФИО]")
    return (f"В {f.get('Суд', '[суд]')}\n\nИстец: {f.get('Истец', '')}\nОтветчик: {f.get('Ответчик', '')}\n"
            f"Цена иска: {f.get('Цена иска', '')}\nГоспошлина: {f.get('Госпошлина', '')}\n\n"
            f"ИСКОВОЕ ЗАЯВЛЕНИЕ о взыскании задолженности по арендной плате и пени\n\n"
            f"Между истцом и ответчиком заключён договор {f.get('Договор', '')}. Ответчик обязательства по внесению платы "
            f"не исполнил. {f.get('Требования на дату', '')}.\n{f.get('Досудебный порядок', '[досудебный порядок]')}.\n\n"
            "На основании ст. 309, 310, 330, 614 ГК РФ прошу взыскать с ответчика основной долг и пени"
            + (" с продолжением начисления пени по день фактической оплаты." if f.get("Пени по день оплаты") == "требуются" else ".")
            + "\n\nПриложения: [перечень]\n\nПредставитель истца [ФИО]")


def draft_docx(draft_title: str, text: str) -> bytes:
    import docx

    doc = docx.Document()
    doc.add_heading(draft_title, level=2)
    for part in (text or "").split("\n"):
        doc.add_paragraph(part)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# --- 4. «Спросить реестр» ---------------------------------------------------------------------

ENTITIES = {"objects": "Объекты реестра", "contracts": "Договоры", "debtors": "Должники", "appeals": "Обращения"}
OBJECT_KINDS = {"земельн": "land", "участ": "land", "помещени": "premise", "здани": "building", "сооружени": "structure",
                "машино": "parking", "незаверш": "unfinished", "движим": "movable", "транспорт": "vehicle",
                "акци": "shares"}
QUESTION_EXAMPLES = ("пустующие помещения казны площадью больше 50 кв. м",
                     "должники с просрочкой более 60 дней и долгом больше 10000",
                     "договоры аренды земельных участков, которые истекают в этом году",
                     "просроченные обращения", "земельные участки на улице Северной")


def _num(text: str) -> Decimal | None:
    return _dec(re.sub(r"[^\d.,]", "", text)) if text else None


def question_rules(question: str) -> dict:
    q = " ".join((question or "").lower().replace("ё", "е").split())
    spec: dict = {"entity": "objects"}
    if any(w in q for w in ("должник", "задолж", "долг")):
        spec["entity"] = "debtors"
    elif "обращени" in q or "заявлени" in q:
        spec["entity"] = "appeals"
    elif "договор" in q:
        spec["entity"] = "contracts"
    for word, code in OBJECT_KINDS.items():
        if word in q:
            spec["object_kind"] = code
            break
    if "казн" in q:
        spec["in_treasury"] = True
    if any(w in q for w in ("пуст", "свобод", "без договор", "не сдан")):
        spec["vacant"] = True
    if any(w in q for w in ("просроч",)):
        spec["overdue"] = True
    if any(w in q for w in ("истека", "заканчива", "окончани")):
        spec["ending"] = "year" if "год" in q else "90"
    if m := re.search(r"(?:площад\w*\s*)?(?:больше|более|от|свыше|>)\s*([\d\s.,]+)\s*(?:кв|м2|м²)", q):
        spec["area_min"] = _num(m.group(1))
    if m := re.search(r"(?:меньше|менее|до|<)\s*([\d\s.,]+)\s*(?:кв|м2|м²)", q):
        spec["area_max"] = _num(m.group(1))
    if m := re.search(r"(?:более|больше|свыше|от)\s*(\d+)\s*(?:дн|день|дней)", q):
        spec["min_days"] = int(m.group(1))
    if m := re.search(r"долг\w*\s*(?:больше|более|свыше|от)\s*([\d\s.,]+)", q):
        spec["min_debt"] = _num(m.group(1))
    if m := re.search(r"(?:на\s+)?(?:улиц\w*|ул\.?|проспект\w*|пр-кт)\s+([а-я0-9\-]+)", q):
        spec["address"] = re.sub(r"(ой|ая|ом|ей|ий|ый|ой)$", "", m.group(1))[:40]
    if spec["entity"] == "contracts" and any(w in q for w in ("земел", "участ")):
        spec["contract_group"] = "land"
    return spec


def question_spec(subsystem, user, question: str) -> tuple[dict, str, str]:
    """Разбор вопроса в фильтр: правила, затем уточнение моделью (только допустимые поля и значения)."""
    spec = question_rules(question)
    if len(spec) > 1:
        return spec, "", ""
    system = ("Ты переводишь вопрос сотрудника в фильтр по базе муниципального имущества. Отвечай только JSON, "
              "используй только перечисленные поля, не придумывай значения, которых нет в вопросе.")
    prompt = (f"Вопрос: «{question}»\nПоля: entity (objects|contracts|debtors|appeals), object_kind (land|building|"
              "structure|premise|parking|unfinished|movable|vehicle|shares), in_treasury (true/false), vacant (true — без "
              "действующего договора), area_min, area_max (кв. м), address (часть адреса), min_days (просрочка, дней), "
              "min_debt (руб.), overdue (true — просроченные обращения), ending (90 или year — договоры, истекающие в срок), "
              f"contract_group (land|property|nto).\nПравила уже нашли: {json.dumps(spec, ensure_ascii=False, default=str)}.\n"
              "Верни итоговый JSON фильтра.")
    try:
        answer, model = ask(subsystem, user, "P01", "ask_registry", system, prompt, json_mode=True, max_tokens=300)
    except AiUnavailable as exc:
        return spec, "", str(exc)
    got = parse_json(answer)
    clean = dict(spec)
    if got.get("entity") in ENTITIES:
        clean["entity"] = got["entity"]
    if got.get("object_kind") in PropertyObject.Kind.values:
        clean["object_kind"] = got["object_kind"]
    for flag in ("in_treasury", "vacant", "overdue"):
        if got.get(flag) is True:
            clean[flag] = True
    for num in ("area_min", "area_max", "min_debt"):
        value = _dec(got.get(num)) if got.get(num) not in (None, "", 0) else None
        if value and value > 0 and str(int(value)) in re.sub(r"\s", "", question):
            clean[num] = value
    if str(got.get("min_days") or "").isdigit() and got["min_days"] and str(got["min_days"]) in question:
        clean["min_days"] = int(got["min_days"])
    if got.get("ending") in ("90", "year", 90):
        clean["ending"] = str(got["ending"])
    if got.get("contract_group") in ("land", "property", "nto"):
        clean["contract_group"] = got["contract_group"]
    addr = str(got.get("address") or "").strip().lower()
    if addr and addr[:4] in question.lower():
        clean["address"] = addr[:60]
    return clean, model, ""


def describe_spec(spec: dict) -> list[str]:
    out = [ENTITIES[spec.get("entity", "objects")]]
    if spec.get("object_kind"):
        out.append(f"вид: {PropertyObject.Kind(spec['object_kind']).label.lower()}")
    if spec.get("in_treasury"):
        out.append("в казне")
    if spec.get("vacant"):
        out.append("без действующего договора")
    if spec.get("area_min"):
        out.append(f"площадь от {spec['area_min']} кв. м")
    if spec.get("area_max"):
        out.append(f"площадь до {spec['area_max']} кв. м")
    if spec.get("address"):
        out.append(f"адрес содержит «{spec['address']}»")
    if spec.get("min_days"):
        out.append(f"просрочка от {spec['min_days']} дн.")
    if spec.get("min_debt"):
        out.append(f"долг от {money(spec['min_debt'])} руб.")
    if spec.get("overdue"):
        out.append("срок ответа истёк")
    if spec.get("ending"):
        out.append("истекают до конца года" if spec["ending"] == "year" else "истекают в ближайшие 90 дней")
    if spec.get("contract_group"):
        out.append({"land": "аренда земли", "property": "аренда имущества", "nto": "НТО"}[spec["contract_group"]])
    return out


def run_spec(subsystem, spec: dict, limit: int = 50) -> dict:
    """Выполняет фильтр по базе. Все числа в ответе — из базы, не из модели."""
    from delayu.models_property_requests import PropertyAppeal
    from delayu.services import property_claims as pc
    from delayu.services import property_settlement as st

    today = timezone.localdate()
    entity = spec.get("entity", "objects")
    rows = []
    if entity == "objects":
        qs = PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE)
        if spec.get("object_kind"):
            qs = qs.filter(kind=spec["object_kind"])
        if spec.get("in_treasury"):
            qs = qs.filter(in_treasury=True)
        if spec.get("vacant"):
            busy = LeaseContract.objects.filter(subsystem=subsystem, status="active").values("items__object")
            qs = qs.filter(subsection__startswith="1.").exclude(pk__in=busy)
        if spec.get("area_min"):
            qs = qs.filter(area__gte=spec["area_min"])
        if spec.get("area_max"):
            qs = qs.filter(area__lte=spec["area_max"])
        if spec.get("address"):
            qs = qs.filter(address__icontains=spec["address"])
        total = qs.count()
        agg = qs.aggregate(a=Sum("area"))["a"]
        for o in qs.order_by("reg_number")[:limit]:
            rows.append({"url": reverse("property-object-detail", args=[o.pk]), "title": f"{o.reg_number} {o.name}",
                         "note": f"{o.get_kind_display()}, {o.address or 'адрес не указан'}"
                                 + (f", {money(o.area)} кв. м" if o.area else "")})
        summary = f"Найдено объектов: {total}" + (f", общая площадь {money(agg)} кв. м" if agg else "")
    elif entity == "contracts":
        qs = LeaseContract.objects.filter(subsystem=subsystem, status="active").select_related("tenant")
        if spec.get("contract_group") in st.GROUPS:
            qs = qs.filter(kind__in=st.GROUPS[spec["contract_group"]][1])
        if spec.get("ending"):
            end = date(today.year, 12, 31) if spec["ending"] == "year" else today + timedelta(days=90)
            qs = qs.filter(date_to__gte=today, date_to__lte=end)
        if spec.get("object_kind"):
            qs = qs.filter(items__object__kind=spec["object_kind"]).distinct()
        if spec.get("address"):
            qs = qs.filter(items__object__address__icontains=spec["address"]).distinct()
        total = qs.count()
        for c in qs.order_by("date_to", "number")[:limit]:
            rows.append({"url": reverse("property-contract-detail", args=[c.pk]), "title": f"Договор № {c.number}",
                         "note": f"{c.tenant.name}; {c.get_kind_display()}; по {c.date_to:%d.%m.%Y}" if c.date_to
                         else f"{c.tenant.name}; {c.get_kind_display()}; бессрочный"})
        summary = f"Найдено договоров: {total}"
    elif entity == "debtors":
        found = pc.debtors(subsystem, today, min_debt=spec.get("min_debt") or ZERO, min_days=spec.get("min_days") or 0,
                           group=spec.get("contract_group") or "", contract_kind="", q=spec.get("address") or "")
        total = len(found)
        debt = sum((r["debt"] for r in found), ZERO)
        for r in found[:limit]:
            rows.append({"url": reverse("property-contract-detail", args=[r["contract"].pk]) + "?tab=claims",
                         "title": f"{r['tenant'].name} — договор № {r['contract'].number}",
                         "note": f"долг {money(r['debt'])} руб., просрочка {r['overdue_days']} дн."})
        summary = f"Должников: {total}, общий долг {money(debt)} руб."
    else:
        qs = PropertyAppeal.objects.filter(subsystem=subsystem)
        if spec.get("overdue"):
            qs = qs.filter(status__in=("registered", "in_work"), deadline__lt=today)
        else:
            qs = qs.filter(status__in=("registered", "in_work", "suspended"))
        if spec.get("address"):
            qs = qs.filter(Q(object__address__icontains=spec["address"]) | Q(summary__icontains=spec["address"]))
        total = qs.count()
        for a in qs.order_by("deadline")[:limit]:
            rows.append({"url": reverse("property-appeal-detail", args=[a.pk]), "title": f"{a.number} — {a.get_kind_display()}",
                         "note": f"{a.applicant_display}; срок {a.deadline:%d.%m.%Y}"})
        summary = f"Найдено обращений: {total}"
    return {"rows": rows, "total": total, "summary": summary, "shown": len(rows)}


# --- 5. сводка руководителю -------------------------------------------------------------------

def weekly_facts(subsystem, today: date | None = None) -> list[tuple[str, str]]:
    from delayu.models_property_claims import Claim, Lawsuit
    from delayu.models_property_payments import Payment
    from delayu.models_property_requests import PropertyAppeal
    from delayu.services import property_analytics, property_deadlines
    from delayu.services.property_settlement import debt_report

    today = today or timezone.localdate()
    start = today - timedelta(days=7)
    appeals = PropertyAppeal.objects.filter(subsystem=subsystem)
    pays = Payment.objects.filter(subsystem=subsystem, date__gt=start, date__lte=today).exclude(status="refunded")
    accrued = (PropertyAccrual.objects.filter(contract__subsystem=subsystem, kind="principal", due_date__gt=start,
                                              due_date__lte=today).aggregate(s=Sum("amount"))["s"] or ZERO)
    debt = debt_report(subsystem, today)
    items = property_deadlines.collect(subsystem, today=today)
    counts = property_deadlines.counts(items)
    egrn = property_analytics.egrn_summary(property_analytics.egrn_state(subsystem, today))
    income = property_analytics.yield_analysis(subsystem, today)
    return [
        ("Период", f"{start + timedelta(days=1):%d.%m.%Y} — {today:%d.%m.%Y}"),
        ("Обращения", (f"поступило {appeals.filter(received_at__gt=start, received_at__lte=today).count()}, "
                      f"дан ответ {appeals.filter(answered_at__gt=start, answered_at__lte=today).count()}, "
                      f"в работе {appeals.filter(status__in=('registered', 'in_work')).count()}, "
                      f"из них просрочено {appeals.filter(status__in=('registered', 'in_work'), deadline__lt=today).count()}")),
        ("Поступления", (f"{pays.count()} платежей на {money(pays.aggregate(s=Sum('amount'))['s'])} руб.; "
                        f"начислено за неделю {money(accrued)} руб.; неразнесённых всего "
                        f"{Payment.objects.filter(subsystem=subsystem, status='unallocated').count()}")),
        ("Задолженность", (f"дебиторская {money(debt['receivable'])} руб., должников "
                          f"{sum(g['count'] for g in debt['groups'])}")),
        ("Претензионная работа", (f"претензий направлено за неделю "
                                 f"{Claim.objects.filter(subsystem=subsystem, sent_at__gt=start, sent_at__lte=today).count()}, "
                                 f"исков в работе {Lawsuit.objects.filter(subsystem=subsystem, status__in=Lawsuit.ACTIVE).count()}")),
        ("Контроль сроков", (f"просрочено {counts.get('overdue', 0)}, истекает в 3 дня {counts.get('soon', 0)}, "
                            f"в плане на 30 дней {counts.get('on_time', 0)}")),
        ("Сверка с ЕГРН", f"с расхождениями {egrn['diff']} из {egrn['total']} объектов, без выписки {egrn['missing']}"),
        ("Доходность", (f"пустующих объектов казны {len(income['vacant'])} (недополучено ~{money(income['vacant_lost'])} руб. в год), "
                       f"договоров со ставкой ниже медианы {len(income['below'])}")),
    ]


def weekly_summary(subsystem, user=None, today: date | None = None) -> dict:
    facts = weekly_facts(subsystem, today)
    fact_text = "\n".join(f"- {k}: {v}" for k, v in facts)
    system = ("Ты готовишь еженедельную сводку для руководителя департамента муниципальной собственности. "
              "5–8 коротких предложений по-русски: главное, риски, что сделать на следующей неделе. "
              "Используй только переданные цифры, ничего не пересчитывай и не добавляй. Без markdown.")
    try:
        text, model = ask(subsystem, user, "P09", "weekly_summary", system, f"Факты за неделю:\n{fact_text}", max_tokens=700)
        offline = ""
    except AiUnavailable as exc:
        model, offline = "", str(exc)
        text = "\n".join(f"{k}: {v}." for k, v in facts)
    return {"facts": facts, "text": text, "model": model, "offline": offline, "created": timezone.localtime()}


def send_weekly_summary(subsystem, summary: dict) -> int:
    from delayu.models import Notification, SubsystemMembership

    users = [m.user for m in SubsystemMembership.objects.filter(subsystem=subsystem).select_related("user", "role")
             if m.user.is_active and m.role.is_subsystem_admin]
    period = dict(summary["facts"]).get("Период", "")
    link = reverse("property-ai-summary")
    for u in users:
        Notification.objects.create(user=u, subsystem=subsystem, title=f"Сводка по контуру за {period}",
                                    body=summary["text"][:4000], link=link, level=Notification.Level.INFO)
    return len(users)
