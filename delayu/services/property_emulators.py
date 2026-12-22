"""Эмуляторы ведомств для отладки и демонстрации: Росреестр, ФНС, ГИС ГМП.

Ответ строится по данным контура с детерминированными расхождениями (от хеша
ключа запроса), чтобы на демо-данных проверялись сравнение, актуализация и
квитирование. Формат ответа — тот же, что у адаптера СМЭВ.
"""

from __future__ import annotations

import hashlib
from datetime import date, timedelta
from decimal import Decimal

from defusedxml import ElementTree as SafeET
from django.utils import timezone
from lxml import etree

from delayu.models_property import PropertyObject, PropertySubject
from delayu.models_property_contracts import PropertyAccrual
from delayu.models_property_integrations import PropertyExchange
from delayu.services import property_gisgmp as gmp
from delayu.services.property_smev import find, findall, response_envelope, text

MO_NAME = "Муниципальное образование город Краснодар"
CHANGED_STREETS = ("ул. Северная, д. 310", "ул. Красная, д. 122", "ул. Ставропольская, д. 75")


def _h(key: str) -> int:
    return int(hashlib.sha1(key.encode("utf-8")).hexdigest()[:8], 16)


def _el(parent, tag: str, value=None, **attrs):
    el = etree.SubElement(parent, tag, {k: str(v) for k, v in attrs.items() if v not in (None, "")})
    if value not in (None, ""):
        el.text = str(value)
    return el


def _error(code: str, message: str):
    root = etree.Element("error")
    _el(root, "code", code)
    _el(root, "message", message)
    return root


def _request(exchange: PropertyExchange):
    root = SafeET.fromstring(exchange.request_xml.encode("utf-8"))
    primary = find(root, "MessagePrimaryContent")
    return next(iter(primary))


def respond(exchange: PropertyExchange) -> str:
    builders = {
        PropertyExchange.Service.EGRN: _egrn,
        PropertyExchange.Service.EGRUL: _egrul,
        PropertyExchange.Service.GISGMP_CHARGES: _charges,
        PropertyExchange.Service.GISGMP_PAYMENTS: _payments,
    }
    builder = builders.get(exchange.service)
    if builder is None:
        from delayu.services.property_persons import emulate as builder
    content = builder(exchange, _request(exchange))
    return response_envelope(exchange.message_id, content)


# --- Росреестр ------------------------------------------------------------------------------------

_EXTRACT_KIND = {
    "land": "land", "building": "build", "structure": "construction", "unfinished": "under_construction",
    "premise": "room", "parking": "car_parking_space", "enk": "unified_real_estate_complex",
}
_RIGHT_TITLES = {
    "ownership": "Собственность", "operative": "Оперативное управление", "economic": "Хозяйственное ведение",
    "permanent_use": "Постоянное (бессрочное) пользование", "common_share": "Общая долевая собственность",
}
_ENC_TITLES = {
    "lease": "Аренда", "free_use": "Безвозмездное (срочное) пользование", "servitude": "Сервитут", "pledge": "Ипотека",
    "arrest": "Арест", "trust": "Доверительное управление", "concession": "Концессия", "other": "Иное ограничение",
}


def _egrn(exchange, request):
    cad = text(request, "cadastralNumber")
    obj = (PropertyObject.objects.filter(subsystem=exchange.subsystem, cadastral_number=cad)
           .select_related("holder").first())
    if obj is None or obj.kind not in _EXTRACT_KIND:
        return _error("NOT_FOUND", f"Объект недвижимости с кадастровым номером {cad} в ЕГРН не найден")
    h = _h(cad)
    today = timezone.localdate()
    root = etree.Element(f"extract_about_property_{_EXTRACT_KIND[obj.kind]}")
    details = _el(root, "details_statement")
    _el(details, "registration_number", f"КУВИ-001/{today.year}-{h % 10**9:09d}")
    _el(details, "date_formation", today.isoformat())
    record = _el(root, f"{_EXTRACT_KIND[obj.kind]}_record")
    common = _el(_el(record, "object"), "common_data")
    _el(common, "cad_number", cad)
    params = _el(record, "params")
    reconciled = PropertyExchange.objects.filter(object=obj, service=PropertyExchange.Service.EGRN,
                                                 status=PropertyExchange.Status.APPLIED, basis__isnull=False).exists()
    if obj.area is not None:
        area = obj.area + (Decimal("0.30") if h % 2 == 0 and not reconciled else Decimal(0))
        _el(_el(params, "area"), "value", f"{area:.2f}")
    if obj.kind == "land":
        use = obj.purpose or "Для размещения объектов социального и коммунально-бытового назначения"
        _el(_el(_el(params, "permitted_use"), "permitted_used_by_document"), "value", use)
    elif obj.purpose:
        _el(params, "purpose", obj.purpose)
    address = obj.address or "г. Краснодар"
    _el(_el(_el(record, "address_location"), "address"), "readable_address",
        f"Российская Федерация, Краснодарский край, {address}")
    if obj.area is not None:
        rate = Decimal("2350.40") if obj.kind == "land" else Decimal("31780.15")
        cost = _el(record, "cost")
        _el(cost, "value", f"{(obj.area * rate).quantize(Decimal('0.01')):.2f}")
        _el(cost, "application_date", date(today.year, 1, 1).isoformat())
    rights = _el(root, "right_records")
    own = _el(rights, "right_record")
    _el(_el(own, "record_info"), "registration_date", date(2019, 1 + h % 12, 1 + h % 27).isoformat())
    data = _el(own, "right_data")
    _el(_el(data, "right_type"), "value", "Собственность")
    _el(data, "right_number", f"{cad}-23/{100 + h % 900}/2019-{1 + h % 9}")
    _el(_el(_el(_el(own, "right_holders"), "right_holder"), "public_formation"), "name", MO_NAME)
    for i, r in enumerate(obj.rights.select_related("holder").filter(date_to__isnull=True).exclude(kind="ownership")):
        rec = _el(rights, "right_record")
        _el(_el(rec, "record_info"), "registration_date", r.date_from.isoformat())
        rd = _el(rec, "right_data")
        _el(_el(rd, "right_type"), "value", _RIGHT_TITLES.get(r.kind, r.get_kind_display()))
        _el(rd, "right_number", r.egrn_number or f"{cad}-23/{200 + (h + i) % 700}/{r.date_from.year}-{2 + i}")
        legal = _el(_el(_el(rec, "right_holders"), "right_holder"), "legal_entity")
        _el(legal, "name", r.holder.name)
        _el(legal, "inn", r.holder.inn)
    restricts = _el(root, "restrict_records")
    for i, e in enumerate(obj.encumbrances.select_related("beneficiary").filter(date_to__isnull=True)):
        rec = _el(restricts, "restrict_record")
        _el(_el(rec, "record_info"), "registration_date", e.date_from.isoformat())
        rd = _el(rec, "restrictions_encumbrances_data")
        _el(rd, "restriction_encumbrance_number",
            e.egrn_number or f"{cad}-23/{300 + (h + i) % 600}/{e.date_from.year}-{3 + i}")
        _el(_el(rd, "restriction_encumbrance_type"), "value", _ENC_TITLES.get(e.kind, e.get_kind_display()))
        period = _el(_el(rd, "period"), "period_info")
        _el(period, "start_date", e.date_from.isoformat())
        if e.date_to:
            _el(period, "end_date", e.date_to.isoformat())
        if e.beneficiary:
            party = _el(_el(_el(rec, "restrict_parties"), "restricted_rights_parties"), "restricted_rights_party")
            subj = _el(party, "subject")
            _el(subj, "name", e.beneficiary.name)
            _el(subj, "inn", e.beneficiary.inn)
    return root


# --- ФНС --------------------------------------------------------------------------------------------

def _egrul(exchange, request):
    inn = text(request, "inn")
    subject = PropertySubject.objects.filter(subsystem=exchange.subsystem, inn=inn).first()
    if subject is None or inn.startswith("000"):
        return _error("NOT_FOUND", f"Сведения по ИНН {inn} в {'ЕГРЮЛ' if len(inn) == 10 else 'ЕГРИП'} не найдены")
    h = _h(inn)
    today = timezone.localdate().isoformat()
    doc = etree.Element("Документ", ИдДок=f"{h:08X}-EGR")
    if len(inn) == 12:
        ip = _el(doc, "СвИП", ОГРНИП=subject.ogrn or f"3{h % 10**14:014d}", ИННФЛ=inn, ДатаВып=today)
        fio = subject.name.replace("Индивидуальный предприниматель", "").replace("ИП ", "").split()
        fl = _el(ip, "СвФЛ")
        _el(fl, "ФИОРус", Фамилия=fio[0] if fio else "", Имя=fio[1] if len(fio) > 1 else "",
            Отчество=fio[2] if len(fio) > 2 else "")
        return doc
    ul = _el(doc, "СвЮЛ", ОГРН=subject.ogrn or f"1{h % 10**12:012d}", ИНН=inn, КПП=subject.kpp or f"2310{h % 10**5:05d}",
             ДатаВып=today, ПолнНаимОПФ="")
    names = _el(ul, "СвНаимЮЛ", НаимЮЛПолн=subject.name)
    _el(names, "СвНаимЮЛСокр", НаимСокр=subject.short_name or subject.name)
    street = CHANGED_STREETS[h % len(CHANGED_STREETS)].split(", д. ")
    adr = _el(_el(ul, "СвАдресЮЛ"), "АдресРФ", Индекс="350000", КодРегион="23", Дом=f"д. {street[1]}")
    _el(adr, "Регион", ТипРегион="КРАЙ", НаимРегион="КРАСНОДАРСКИЙ")
    _el(adr, "Город", ТипГород="Г.", НаимГород="КРАСНОДАР")
    _el(adr, "Улица", ТипУлица="УЛ.", НаимУлица=street[0].replace("ул. ", "").upper())
    head = _el(ul, "СведДолжнФЛ")
    _el(head, "СвФЛ", Фамилия="Петров", Имя="Сергей", Отчество="Николаевич")
    _el(head, "СвДолжн", НаимДолжн="ДИРЕКТОР" if subject.kind == "legal" else "ГЛАВА")
    if h % 17 == 0 and subject.kind == "legal":
        _el(ul, "СвПрекрЮЛ", ДатаПрекрЮЛ=(timezone.localdate() - timedelta(days=40)).isoformat())
    return doc


# --- ГИС ГМП -----------------------------------------------------------------------------------------

def _charges(exchange, request):
    root = etree.Element("ImportChargesResponse")
    for charge in findall(request, "ImportedCharge"):
        uin = charge.get("supplierBillID") or ""
        change = find(charge, "ChangeStatus")
        payer = find(charge, "Payer")
        problems = []
        if not gmp.valid_uin(uin):
            problems.append(("21", "Неверный УИН (контрольный разряд или длина)"))
        if (change is None or change.get("meaning") != gmp.CHANGE["cancel"]) and int(charge.get("totalAmount") or 0) <= 0:
            problems.append(("22", "Сумма начисления должна быть больше нуля"))
        if len(charge.get("kbk") or "") != 20:
            problems.append(("23", "КБК должен содержать 20 знаков"))
        if len(charge.get("oktmo") or "") not in (8, 11):
            problems.append(("24", "ОКТМО должен содержать 8 или 11 знаков"))
        if payer is None or len(payer.get("payerIdentifier") or "") < 13:
            problems.append(("25", "Неверный идентификатор плательщика"))
        code, description = problems[0] if problems else ("0", "Успешно")
        _el(root, "ImportProtocol", entityID=charge.get("Id"), code=code, description=description)
    return root


def _payments(exchange, request):
    interval = find(request, "TimeInterval")
    start = date.fromisoformat(interval.get("startDate"))
    end = date.fromisoformat(interval.get("endDate"))
    today = timezone.localdate()
    root = etree.Element("ExportPaymentsResponse", hasMore="false")
    accruals = (PropertyAccrual.objects.filter(contract__subsystem=exchange.subsystem,
                                               gis_gmp_status__in=("accepted", "partial", "paid"))
                .exclude(uin="").select_related("contract__tenant", "obligation").order_by("due_date", "pk"))
    for a in accruals:
        h = _h(a.uin)
        if h % 3 == 0 or a.gis_gmp_amount is None:
            continue
        paid_on = a.due_date - timedelta(days=h % 5)
        if not (start <= paid_on <= end) or paid_on > today:
            continue
        info = _el(root, "PaymentInfo", paymentId=f"{h % 10**10:010d}{a.uin[-15:]}", supplierBillID=a.uin,
                   paymentDate=paid_on.isoformat(), amount=gmp._kopecks(a.gis_gmp_amount), purpose=gmp.purpose(a),
                   kbk=a.obligation.kbk, oktmo=a.obligation.oktmo)
        try:
            identifier = gmp.payer_identifier(a.contract.tenant)
        except gmp.GisGmpError:
            identifier = "0"
        _el(info, "Payer", payerIdentifier=identifier, payerName=a.contract.tenant.name)
        _el(info, "AccDoc", accDocNo=str(100 + h % 900), accDocDate=paid_on.isoformat())
    return root
