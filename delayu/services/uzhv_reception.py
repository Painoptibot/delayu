"""Сверка номера РК с регистрацией приёмной в СЭД «ДЕЛО».

Проверка идёт отдельно от сохранения. Одна карточка даёт номер в написании приёмной.
Если карточки нет, сохранение не останавливается: номер остаётся как его ввели.
Текст карточки не сохраняется и в «ДЕЛО» ничего не пишется.
"""
from __future__ import annotations

import json
import os
import re
import ssl
from datetime import date, datetime
from http.cookiejar import CookieJar
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, HTTPSHandler, Request, build_opener

_SPACE = re.compile(r"[\s\\]+")
_SESSION = {"opener": None}
# Услуги Упр. по жилищным вопросам АМОГК. В этой группе лежат заявления, номер вида 22/2865-у.
UZHV_SERVICE_GROUP = "0.6PM.8O1.93O.19CA."


def normalize_reception_number(value: str) -> str:
    return _SPACE.sub("", (value or "").strip()).casefold().replace("ё", "е")


def same_reception_number(left: str, right: str) -> bool:
    return bool(normalize_reception_number(left)) and normalize_reception_number(left) == normalize_reception_number(right)


RECEPTION_SESSION = "uzhv_reception_check"


def preview_reception_number(number: str, *, on: date | None = None, fetch=None) -> dict:
    """Состояние сверки для значка в поле. Сохранение из-за этого не прерывается."""
    typed = (number or "").strip()[:64]
    if not typed:
        return {"state": "empty", "number": "", "message": ""}
    try:
        card = _one_card(typed, on=on, fetch=fetch)
    except ValueError as exc:
        return {
            "state": _preview_state(str(exc)),
            "number": typed,
            "message": _preview_message(str(exc)),
        }
    return {
        "state": "found",
        "number": str(card.get("FREE_NUM") or "").strip(),
        "message": "Номер есть в приёмной.",
        "registered_on": _shown_day(card),
    }


def remember_reception(number: str, on: date | None, result: dict) -> dict:
    typed = (number or "").strip()[:64]
    return {
        "norm": normalize_reception_number(typed),
        "day": on.isoformat() if on else "",
        "state": result.get("state") or "empty",
        "number": (result.get("number") or "")[:64],
    }


def accept_posted_reception(typed: str, *, on: date | None, remembered) -> tuple[str, bool]:
    """Берёт уже выполненную сверку. Повторно в приёмную не ходит."""
    typed = (typed or "").strip()[:64]
    if not typed:
        return "", False
    if not isinstance(remembered, dict):
        return typed, False
    day = on.isoformat() if on else ""
    if remembered.get("day") != day or remembered.get("norm") != normalize_reception_number(typed):
        return typed, False
    canonical = str(remembered.get("number") or "").strip()
    if remembered.get("state") == "found" and same_reception_number(canonical, typed):
        return canonical, True
    return typed, False


def _preview_state(text: str) -> str:
    if "несколько" in text:
        return "many"
    if any(
        part in text
        for part in (
            "не отвечает",
            "не настроена",
            "не приняла",
            "не карточкой",
            "не списком",
            "другая система",
            "не пустила",
            "не подтвердила",
        )
    ):
        return "down"
    return "missing"


def _preview_message(text: str) -> str:
    cleaned = text.replace(" Номер не записан.", "").replace("Номер не записан.", "")
    cleaned = cleaned.replace(" Номер не записан, повторите сохранение.", "")
    cleaned = cleaned.replace("Номер не записан, повторите сохранение.", "")
    return cleaned.strip() or "Номер не найден в приёмной."


def resolve_reception_number(typed: str, previous: str, checked: bool, *, on: date | None, fetch=None) -> tuple[str, bool]:
    """Возвращает номер из приёмной и признак, что он сверен."""
    typed = (typed or "").strip()
    if not typed:
        return "", False
    if checked and same_reception_number(previous, typed):
        return previous, True
    number, _isn = confirm_reception_number(typed, on=on, fetch=fetch)
    return number, True


def confirm_reception_number(number: str, *, on: date | None = None, fetch=None) -> tuple[str, str]:
    """Точный номер карточки приёмной и её идентификатор. Иначе ошибка, номер не берётся."""
    card = _one_card(number, on=on, fetch=fetch)
    return str(card.get("FREE_NUM") or "").strip(), str(card.get("ISN_DOC") or "").strip()


def _one_card(number: str, *, on: date | None, fetch=None) -> dict:
    """Одна карточка группы услуг. Дата заявления не обязана совпасть с датой письма."""
    wanted = normalize_reception_number(number)
    if not wanted:
        raise ValueError("Впишите номер, который поставила приёмная.")
    loader = fetch or fetch_cards
    queries = [number.strip()]
    compact = _SPACE.sub("", queries[0])
    if compact and compact != queries[0]:
        queries.append(compact)
    matches = []
    try:
        for query in queries:
            payload = loader(query, on)
            if isinstance(payload, dict) and "odata.error" in payload:
                raise ValueError("Приёмная не приняла номер. Номер не записан.")
            matches = _exact_cards(payload, wanted)
            if matches:
                break
    except (OSError, TimeoutError, HTTPError, URLError) as exc:
        raise ValueError("Приёмная сейчас не отвечает. Номер не записан.") from exc
    if not matches:
        raise ValueError("В приёмной нет карточки с таким номером. Номер не записан.")
    if len(matches) > 1 and on is not None:
        same_day = [card for card in matches if _card_day(card) == on]
        if len(same_day) == 1:
            matches = same_day
    if len(matches) > 1:
        raise ValueError("В приёмной несколько карточек с этим номером. Номер не записан.")
    card = matches[0]
    canonical = str(card.get("FREE_NUM") or "").strip()
    if not same_reception_number(canonical, number):
        raise ValueError("Приёмная вернула другой номер. Номер не записан.")
    return card


def _card_day(card: dict) -> date | None:
    raw = str(card.get("DOC_DATE") or "").strip()
    head = raw[:10]
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(head, fmt).date()
        except ValueError:
            continue
    return None


def _shown_day(card: dict) -> str:
    day = _card_day(card)
    return day.strftime("%d.%m.%Y") if day else ""


def _exact_cards(payload, wanted: str) -> list[dict]:
    if not isinstance(payload, dict):
        raise ValueError("Приёмная ответила не карточкой. Номер не записан.")
    rows = payload.get("value")
    if rows is None:
        rows = payload.get("result")
    if not isinstance(rows, list):
        raise ValueError("Приёмная ответила не списком карточек. Номер не записан.")
    found = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        number = str(row.get("FREE_NUM") or "").strip()
        if number and normalize_reception_number(number) == wanted:
            found.append(row)
    return found


def _fetch_proxy(number: str, on: date | None) -> dict:
    url = (os.environ.get("DELAYU_DELO_PROXY_URL") or "").strip()
    token = (os.environ.get("DELAYU_DELO_PROXY_TOKEN") or "").strip()
    if not url or not token:
        raise ValueError("Сверка с приёмной не настроена. Номер не записан.")
    body = json.dumps(
        {"number": number, "day": on.strftime("%d/%m/%Y") if on else ""},
        ensure_ascii=False,
    ).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "X-Uzhv-Token": token,
    }
    host = (os.environ.get("DELAYU_DELO_PROXY_HOST") or "").strip()
    if host:
        headers["Host"] = host
    req = Request(url, data=body, headers=headers, method="POST")
    context = ssl._create_unverified_context()
    opener = build_opener(HTTPSHandler(context=context))
    try:
        raw = opener.open(req, timeout=25).read().decode("utf-8", "replace")
    except HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("Приёмная ответила не карточкой. Номер не записан.") from exc
    if isinstance(data, dict) and data.get("error"):
        raise ValueError("Приёмная сейчас не отвечает. Номер не записан.")
    return data if isinstance(data, dict) else {"value": data}


def fetch_cards(number: str, on: date | None) -> dict:
    if (os.environ.get("DELAYU_DELO_PROXY_URL") or "").strip():
        return _fetch_proxy(number, on)
    user = (os.environ.get("DELAYU_DELO_USER") or "").strip()
    password = os.environ.get("DELAYU_DELO_PASSWORD") or ""
    if not user or not password:
        raise ValueError("Сверка с приёмной не настроена. Номер не записан.")
    opener = _opener()
    _login(opener, user, password)
    criteria = {"Rc.RegNum": number}
    group = (os.environ.get("DELAYU_DELO_GROUP") or UZHV_SERVICE_GROUP).strip()
    if group:
        criteria["Rc.DocGroup"] = group
    api = (os.environ.get("DELAYU_DELO_API_URL") or "https://sed.krd.ru/CoreHost/odata/").rstrip("/") + "/"
    url = api + "DOC_RC?" + urlencode({"criteries": json.dumps(criteria, ensure_ascii=False)})
    raw = _request(opener, url)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("Приёмная ответила не карточкой. Номер не записан.") from exc
    if isinstance(data, dict) and (data.get("error") or data.get("Error") or data.get("Message") == "NO_SESSION"):
        raise ValueError("Приёмная не подтвердила сессию. Номер не записан.")
    return data if isinstance(data, dict) else {"value": data}


def _opener():
    if _SESSION["opener"] is None:
        context = ssl._create_unverified_context()
        _SESSION["opener"] = build_opener(
            HTTPCookieProcessor(CookieJar()),
            HTTPSHandler(context=context),
        )
    return _SESSION["opener"]


def _login(opener, user: str, password: str) -> None:
    base = "https://sed.krd.ru"
    _request(opener, base + "/")
    auth = (os.environ.get("DELAYU_DELO_AUTH_URL") or base + "/CoreHost/identity/api/login").strip()
    body = json.dumps(
        {"user": user, "password": password, "items": {"RETURN_URL": None}},
        ensure_ascii=False,
    ).encode("utf-8")
    raw = _request(
        opener,
        auth,
        data=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Origin": base,
            "Referer": base + "/identity/",
            "User-Agent": "Mozilla/5.0",
        },
    )
    if "ANOTHER_SESSION" in raw:
        raise ValueError("С «ДЕЛО» сейчас работает другая система. Номер не записан, повторите сохранение.")
    if "UserId" not in raw:
        raise ValueError("Приёмная не пустила к карточкам. Номер не записан.")


def _request(opener, url: str, *, data=None, headers=None) -> str:
    req = Request(url, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
    try:
        with opener.open(req, timeout=25) as response:
            return response.read().decode("utf-8", "replace")
    except HTTPError as exc:
        return exc.read().decode("utf-8", "replace")
