"""Маски, подсказки DaData и проверки реквизитов на формах контура имущества."""

from __future__ import annotations

import json
import re

from delayu.services.property_egrul import inn_checksum_ok
from delayu.services.uzhv_validation import validate_snils

INN_FIELDS = {"inn", "payer_inn", "payee_inn", "subject_inn"}
KPP_FIELDS = {"kpp", "payer_kpp", "payee_kpp"}
OGRN_FIELDS = {"ogrn"}
SNILS_FIELDS = {"snils"}
CADASTRAL_FIELDS = {"cadastral_number"}
OKTMO_FIELDS = {"oktmo", "default_oktmo"}
KBK_FIELDS = {"kbk", "gisgmp_kbk"}
BIK_FIELDS = {"bik"}
UIN_FIELDS = {"uin"}
PHONE_FIELDS = {"phone"}
ACCOUNT_FIELDS = {"treasury_account", "corr_account"}

MASK_BY_FIELD = {
    **{name: "inn" for name in INN_FIELDS},
    **{name: "kpp" for name in KPP_FIELDS},
    **{name: "ogrn" for name in OGRN_FIELDS},
    **{name: "snils" for name in SNILS_FIELDS},
    **{name: "cadastral" for name in CADASTRAL_FIELDS},
    **{name: "oktmo" for name in OKTMO_FIELDS},
    **{name: "kbk" for name in KBK_FIELDS},
    **{name: "bik" for name in BIK_FIELDS},
    **{name: "uin" for name in UIN_FIELDS},
    **{name: "phone" for name in PHONE_FIELDS},
    **{name: "account" for name in ACCOUNT_FIELDS},
}

DADATA_BY_FIELD = {
    "address": "address",
    "legal_address": "address",
    "postal_address": "address",
    "phone": "phone",
    "email": "email",
    "bank_name": "bank",
    "bik": "bank",
    "payer_name": "party",
    "payee_name": "party",
    "applicant_name": "fio",
    "applicant": "fio",
    "counterparty": "party",
}

PARTY_FILL = {
    "payer_name": {"payer_inn": "inn", "payer_kpp": "kpp"},
    "payee_name": {"payee_inn": "inn", "payee_kpp": "kpp", "bik": "bic"},
    "bank_name": {"bik": "bic"},
    "bik": {"bank_name": "name.payment"},
}

CADASTRAL_RE = re.compile(r"^\d{2}:\d{2}:\d{6,7}:\d{1,9}$")


def digits(value) -> str:
    return re.sub(r"\D", "", str(value or ""))


def ogrn_checksum_ok(value: str) -> bool:
    raw = digits(value)
    if len(raw) == 13:
        return int(raw[:12]) % 11 % 10 == int(raw[12])
    if len(raw) == 15:
        return int(raw[:14]) % 13 % 10 == int(raw[14])
    return False


def apply_field_chrome(name: str, widget) -> None:
    mask = MASK_BY_FIELD.get(name)
    if mask:
        widget.attrs["data-mask"] = mask
        widget.attrs.setdefault("inputmode", "numeric" if mask != "phone" else "tel")
        widget.attrs.setdefault("autocomplete", "off")
    dadata = DADATA_BY_FIELD.get(name)
    if dadata:
        widget.attrs["data-dadata"] = dadata
        widget.attrs["autocomplete"] = "off"
        fill = PARTY_FILL.get(name)
        if fill:
            widget.attrs["data-dadata-fill"] = json.dumps(fill, ensure_ascii=False)


def _previous(form, name: str) -> str:
    instance = getattr(form, "instance", None)
    if instance is None or not getattr(instance, "pk", None):
        return ""
    return str(getattr(instance, name, "") or "")


def apply_requisite_checks(form) -> None:
    data = getattr(form, "cleaned_data", None) or {}
    for name, value in list(data.items()):
        if value in (None, ""):
            continue
        text = str(value).strip()
        previous = _previous(form, name)
        if name in INN_FIELDS:
            raw = digits(text)
            if not raw.isdigit() or len(raw) not in (10, 12):
                form.add_error(name, "ИНН — 10 цифр для организации или 12 для физического лица.")
            elif name == "inn" and raw != digits(previous) and not inn_checksum_ok(raw):
                form.add_error(name, "ИНН не проходит проверку контрольной суммы.")
            else:
                data[name] = raw
        elif name in KPP_FIELDS:
            raw = digits(text)
            if len(raw) != 9:
                form.add_error(name, "КПП — 9 цифр.")
            else:
                data[name] = raw
        elif name in OGRN_FIELDS:
            raw = digits(text)
            if len(raw) not in (13, 15):
                form.add_error(name, "ОГРН — 13 цифр, ОГРНИП — 15 цифр.")
            elif raw != digits(previous) and not ogrn_checksum_ok(raw):
                form.add_error(name, "ОГРН не проходит проверку контрольной суммы.")
            else:
                data[name] = raw
        elif name in SNILS_FIELDS:
            if digits(text) != digits(previous):
                ok, message = validate_snils(text)
                if not ok:
                    form.add_error(name, message)
        elif name in CADASTRAL_FIELDS:
            if text.count(":") >= 3 and not CADASTRAL_RE.match(text):
                form.add_error(name, "Формат кадастрового номера: 23:43:0000000:123.")
        elif name in OKTMO_FIELDS:
            raw = digits(text)
            if len(raw) not in (8, 11):
                form.add_error(name, "ОКТМО — 8 или 11 цифр.")
            else:
                data[name] = raw
        elif name in KBK_FIELDS:
            raw = digits(text)
            if len(raw) != 20:
                form.add_error(name, "КБК — 20 цифр.")
            else:
                data[name] = raw
        elif name in BIK_FIELDS:
            raw = digits(text)
            if len(raw) != 9:
                form.add_error(name, "БИК — 9 цифр.")
            else:
                data[name] = raw
        elif name in UIN_FIELDS:
            raw = digits(text)
            if len(raw) not in (20, 25):
                form.add_error(name, "УИН — 20 или 25 цифр.")
            else:
                data[name] = raw
        elif name in ACCOUNT_FIELDS:
            raw = digits(text)
            if len(raw) != 20:
                form.add_error(name, "Счёт — 20 цифр.")
            else:
                data[name] = raw
        elif name in PHONE_FIELDS:
            raw = digits(text)
            if raw and len(raw) not in (10, 11):
                form.add_error(name, "Телефон — 10 или 11 цифр.")
