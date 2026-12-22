"""Входящие наборы САУМИ для жилфонда.

Дом — отдельно стоящее здание. Квартира — жилое помещение.
Нежилые части, земля и прочее имущество в наборы не входят.
"""
from __future__ import annotations

import re

from django.db import connection

from delayu.services.uzhv_address import parse_house_address
from delayu.services.uzhv_saumi import normalize_saumi_address

PAREN = re.compile(r"\(([^()]*)\)\s*$")
DUMP_ADDR = re.compile(
    r"^(?P<street>.+?),\s*(?P<house>\d+(?:/\d+)*[А-ЯA-Za-zа-я]?)\s*-\s*(?P<rest>.+)$"
)
SKIP_PREFIXES = (
    "нежилое",
    "этаж",
    "встроенное",
    "подвал",
    "часть",
    "пристроенное",
    "цокольный",
    "литера",
    "антресоль",
    "мансардный",
    "вестибюль",
    "машино-место",
    "чердак",
    "коридор",
    "мезонин",
    "туалет",
)


def _clean(value) -> str:
    return str(value or "").strip().strip('"')


def dump_flag(value) -> str:
    text = _clean(value).upper().replace("Ё", "Е")
    if text in {"Y", "YES", "1", "ДА", "TRUE"}:
        return "да"
    if text in {"N", "NO", "0", "НЕТ", "FALSE"}:
        return "нет"
    return ""


def dump_date(value) -> str:
    text = _clean(value)
    return text[:10] if text else ""


def classify_dump_row(name: str, apartment: str) -> str:
    """house, apartment или skip."""
    if _clean(apartment):
        return "apartment"
    text = _clean(name).lower().replace("ё", "е")
    if text.startswith("отдельностоящее"):
        return "house"
    if text.startswith("жилое"):
        return "apartment"
    if any(text.startswith(prefix) for prefix in SKIP_PREFIXES):
        return "skip"
    return "skip"


def parenthetical_address(name: str) -> str:
    match = PAREN.search(_clean(name))
    return match.group(1).strip() if match else ""


def rewrite_dump_address(text: str) -> str:
    """Приводит строку вида «улица, дом - корпус, литер» к адресу жилфонда."""
    raw = " ".join(_clean(text).split())
    match = DUMP_ADDR.match(raw)
    if not match:
        return raw
    street = match.group("street").strip(" ,")
    house = match.group("house")
    rest = match.group("rest")
    liter = ""
    liter_match = re.search(r"([A-Za-zА-Яа-яЁё])\.", rest)
    if liter_match:
        liter = " литер " + liter_match.group(1)
    return f"{street}, д. {house}{liter}"


def compose_house_address(line_address: str, name: str) -> str:
    source = _clean(line_address) or parenthetical_address(name)
    if not source:
        return ""
    parsed = parse_house_address(normalize_saumi_address(source))
    if parsed.house and parsed.name:
        return source
    rewritten = rewrite_dump_address(source)
    parsed = parse_house_address(normalize_saumi_address(rewritten))
    if parsed.house and parsed.name:
        return rewritten
    return source


def address_is_parseable(address: str) -> bool:
    parsed = parse_house_address(normalize_saumi_address(address))
    return bool(parsed.house and parsed.name)


def history_record(document_id, number, date, type_id, movement_type_id, object_id) -> dict:
    """История без пояснения, субъектов и лицевых счетов."""
    return {
        "document_id": "" if document_id is None else str(document_id),
        "number": _clean(number),
        "date": "" if date is None else str(date),
        "type_id": "" if type_id is None else str(type_id),
        "movement_type_id": "" if movement_type_id is None else str(movement_type_id),
        "object_id": "" if object_id is None else str(object_id),
    }


DOC_TYPE_NAMES = {
    "741": "Решение",
    "742": "Приказ департамента муниципальной собственности и городских земель",
    "743": "Постановление",
    "744": "Распоряжение",
    "745": "Договор купли-продажи",
    "746": "Договор мены",
    "747": "К документу",
    "748": "Свидетельство о государственной регистрации права",
    "761": "Приложение к постановлению",
    "782": "Отчёт об оценке",
    "822": "Реестр поступлений",
    "823": "Договор аренды",
    "862": "Договор о безвозмездной передаче в муниципальную собственность",
    "882": "Дополнительное соглашение к договору аренды",
    "902": "План приватизации",
    "922": "Акт приёмки в эксплуатацию",
    "943": "Справка БТИ",
    "1003": "Изменение в план приватизации",
    "1023": "Договор передачи жилья",
    "1043": "Договор о передаче в муниципальную собственность",
    "1044": "Протокол комиссии",
    "1144": "Мировое соглашение",
    "1204": "Договор безвозмездного пользования",
    "1224": "Договор переуступки права аренды земельного участка",
    "1244": "Соглашение о внесении изменений в договор аренды земельного участка",
    "1264": "Уведомление Росреестра",
    "1304": "Определение арбитражного суда",
    "1364": "Акт государственной приёмочной комиссии",
    "1444": "Договор найма жилого помещения коммерческого использования",
    "1524": "Передаточный акт",
    "1544": "Письмо",
    "1546": "Инвентарное дело",
    "1549": "Муниципальный контракт",
    "1578": "Договор о совместной деятельности",
    "1579": "Договор аренды муниципального имущества",
    "1606": "Письмо администрации",
    "1607": "Письмо департамента",
    "1629": "Акт выполненных работ",
    "1652": "Контракт",
    "1655": "Договор аренды земельного участка",
    "1657": "Техническое заключение",
    "1660": "Разрешение на ввод объекта в эксплуатацию",
    "1661": "Служебная записка",
    "1683": "Договор о компенсации убытков",
    "1713": "Договор аренды муниципального имущества",
    "1734": "Акт обследования",
    "1735": "Акт о сносе строений",
    "1736": "Соглашение о порядке общей долевой собственности",
    "1737": "Акт межведомственной комиссии",
    "1742": "Свидетельство о государственной регистрации права",
    "1765": "Свидетельство о праве на наследство",
    "1772": "Дополнительное соглашение",
    "1792": "Кадастровый паспорт",
    "1794": "Выписка из лицевого счёта",
    "1799": "Выписка из ЕГРН",
    "1888": "Соглашение о мене жилыми помещениями",
    "1909": "Соглашение о передаче прав и обязанностей по договору аренды",
    "1950": "Решение суда",
    "2012": "Договор пожертвования",
    "2092": "Акт о признании задолженности безнадёжной к взысканию",
    "2112": "Движение по учёту",
    "2252": "Декларация об объекте недвижимости",
    "2272": "Кассационное определение",
    "2352": "Инвентарная карточка учёта основных средств",
    "2413": "Соглашение о расторжении договора аренды",
    "2494": "Апелляционное определение",
    "2637": "Выписка из реестра муниципального имущества",
    "2677": "Свидетельство о смерти",
    "3017": "Договор о безвозмездной передаче",
    "3057": "Кадастровая выписка",
    "3077": "Выписка из ЕГРН",
    "3117": "Свидетельство о государственной регистрации права",
    "3257": "Договор о присоединении учреждения",
    "3621": "Соглашение о расторжении договора безвозмездного пользования",
    "3717": "Соглашение об изъятии недвижимого имущества для муниципальных нужд",
    "3737": "Заочное решение суда",
    "3877": "Лист записи ЕГРЮЛ",
    "3917": "Исполнительный лист",
    "4037": "Выписка из ЕГРН",
    "4057": "Уведомление Росреестра",
    "4117": "Акт приёма-передачи имущества",
    "4437": "Постановление суда кассационной инстанции",
    "4477": "Решение суда",
    "4577": "Договор о передаче имущества края в муниципальную собственность",
    "4597": "Договор передачи жилья в собственность",
    "4637": "Договор уступки права требования",
    "4639": "Акт приёма-передачи",
    "4697": "Справка БТИ о сносе",
    "4717": "Сведения БТИ о сносе",
    "4817": "Договор передачи квартиры в собственность",
    "4818": "Договор передачи квартиры в совместную собственность",
    "4977": "Письмо департамента",
    "5057": "Выписка из протокола",
    "5157": "Договор пожертвования",
    "5338": "Концессионное соглашение",
    "5358": "Выписка из ЕГРН",
    "5437": "Договор передачи квартиры в собственность",
    "5877": "Договор передачи квартиры в собственность",
    "5937": "Договор безвозмездной передачи",
    "6001": "Акт разборки",
    "6157": "Договор об ответственном хранении имущества",
    "6158": "Соглашение о внесении изменений в договор аренды земельного участка",
    "6197": "Договор безвозмездной передачи",
    "6245": "Документ о приёмке",
    "6246": "Договор купли-продажи",
    "6247": "Выписка из решения суда",
    "6257": "Ордер на жилое помещение",
    "6277": "Договор найма жилого помещения в общежитии",
    "6297": "Договор найма специализированного жилого помещения",
    "6298": "Договор найма жилого помещения маневренного фонда",
    "6299": "Решение суда",
    "6300": "Договор социального найма жилого помещения",
    "6302": "Документ о приёмке",
    "6317": "Письмо об изменении договора найма",
    "6345": "Уведомление о сносе",
    "6417": "Выписка из ЕГРН",
    "6638": "Договор безвозмездного пользования жилым помещением",
    "6877": "Договор купли-продажи арестованного имущества",
    "7137": "Договор о передаче в безвозмездное владение и пользование",
    "7177": "Договор о закреплении муниципального имущества в хозяйственное ведение",
    "7197": "Дополнительное соглашение к договору безвозмездного владения и пользования",
    "7498": "Постановление суда надзорной инстанции",
    "7578": "Решение о прекращении признания активами объектов нефинансовых активов",
}


def document_type_name(type_id="") -> str:
    code = _clean(type_id)
    if not code:
        return "Документ без вида"
    return DOC_TYPE_NAMES.get(code, "Вид " + code)


def history_title(number, date, type_id="", movement_type_id="") -> str:
    title = document_type_name(type_id)
    if _clean(number):
        title += " № " + _clean(number)
    if date:
        title += " от " + str(date)[:10]
    if _clean(movement_type_id):
        title += " · вид движения " + _clean(movement_type_id)
    return title


def do_not_live_flag(value) -> bool:
    return _clean(value).upper() in {"Y", "1", "TRUE", "ДА"}


def current_state_record(object_id, movement_type_id, share, state_id, do_not_live, exists_end) -> dict:
    """Текущее состояние регистра без субъектов и лицевых счетов."""
    return {
        "object_id": "" if object_id is None else str(object_id),
        "movement_type_id": "" if movement_type_id is None else str(movement_type_id),
        "share": "" if share is None else str(share),
        "state_id": "" if state_id is None else str(state_id),
        "do_not_live": do_not_live_flag(do_not_live),
        "closed": exists_end is not None and str(exists_end).strip() != "",
    }


def _raw_ready() -> bool:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT COUNT(*)
            FROM information_schema.tables
            WHERE table_schema = 'saumi_raw'
              AND table_name IN ('buildings', 'address', 'saumi_objects_line')
            """
        )
        return cursor.fetchone()[0] == 3


def read_house_set() -> list[dict]:
    if not _raw_ready():
        return []
    rows = []
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT b.id, b.objects_id, b.square, b.floorcount, b.buildyear, b.enteryear,
                   b.kadastrno, b.apart_count, b.exists_end, b.exists_since, b.do_not_live, b.basebuilding,
                   a.appartment, split_part(l.raw, ';', 4), split_part(l.raw, ';', 6),
                   b.living_square, b.useful_square, b.help_square, b.levelname, b.enter_date,
                   b.change_date, b.change_doc, b.kadastrno_base, b.kadno_date, b.info,
                   b.buildtypes_id, b.buildmaterial_id, b.build_purpose_id, b.isrealestate,
                   b.places_general, b.floorcount_in, b.bl_electric, b.bl_water, b.bl_hot,
                   b.bl_hwater, b.bl_drain, b.bl_gaz, b.bl_vent, b.bl_lift, b.bl_garbagebin,
                   b.bl_phone, b.bl_tv, b.on_facade, a.btiliter
            FROM saumi_raw.buildings b
            LEFT JOIN saumi_raw.address a ON a.id = b.address_id
            LEFT JOIN saumi_raw.saumi_objects_line l
              ON split_part(l.raw, ';', 1) = b.objects_id::text
            """
        )
        for record in cursor.fetchall():
            name = _clean(record[13])
            apartment = _clean(record[12])
            kind = classify_dump_row(name, apartment)
            if kind != "house":
                continue
            address = compose_house_address(_clean(record[14]), name)
            rows.append(
                {
                    "saumi_key": str(record[0]),
                    "object_key": "" if record[1] is None else str(record[1]),
                    "square": record[2],
                    "floors": record[3],
                    "year_built": record[4],
                    "year_entered": record[5],
                    "cadastral": record[6] or "",
                    "apartments": record[7],
                    "exists_end": record[8],
                    "exists_since": record[9],
                    "do_not_live": record[10],
                    "name": name,
                    "address": address,
                    "closed": record[8] is not None,
                    "living_square": record[15],
                    "useful_square": record[16],
                    "help_square": record[17],
                    "levelname": _clean(record[18]),
                    "enter_date": dump_date(record[19]),
                    "change_date": dump_date(record[20]),
                    "change_doc": _clean(record[21]),
                    "cadastral_base": _clean(record[22]),
                    "cadastral_date": dump_date(record[23]),
                    "info": _clean(record[24]),
                    "build_type": _clean(record[25]),
                    "build_material": _clean(record[26]),
                    "build_purpose": _clean(record[27]),
                    "is_real_estate": dump_flag(record[28]),
                    "places": dump_flag(record[29]) or _clean(record[29]),
                    "floors_in": _clean(record[30]),
                    "electric": dump_flag(record[31]),
                    "water": dump_flag(record[32]),
                    "hot_water": dump_flag(record[33]),
                    "household_water": dump_flag(record[34]),
                    "drain": dump_flag(record[35]),
                    "gas": dump_flag(record[36]),
                    "vent": dump_flag(record[37]),
                    "lift": dump_flag(record[38]),
                    "garbage": dump_flag(record[39]),
                    "phone": dump_flag(record[40]),
                    "tv": dump_flag(record[41]),
                    "facade": dump_flag(record[42]),
                    "liter": _clean(record[43]),
                }
            )
    return rows


def read_apartment_set() -> list[dict]:
    if not _raw_ready():
        return []
    rows = []
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT b.id, b.objects_id, b.square, b.living_square, b.kadastrno,
                   b.exists_end, b.exists_since, b.do_not_live, b.basebuilding, a.appartment,
                   split_part(l.raw, ';', 4), b.useful_square, b.help_square, b.floorcount_in,
                   b.levelname, b.change_date, b.change_doc, b.info, b.kadno_date, b.kadastrno_base
            FROM saumi_raw.buildings b
            LEFT JOIN saumi_raw.address a ON a.id = b.address_id
            LEFT JOIN saumi_raw.saumi_objects_line l
              ON split_part(l.raw, ';', 1) = b.objects_id::text
            """
        )
        for record in cursor.fetchall():
            name = _clean(record[10])
            apartment = _clean(record[9])
            if classify_dump_row(name, apartment) != "apartment":
                continue
            number = apartment
            if not number and name.lower().replace("ё", "е").startswith("жилое"):
                number = ""
            rows.append(
                {
                    "saumi_key": str(record[0]),
                    "object_key": "" if record[1] is None else str(record[1]),
                    "square": record[2],
                    "living_square": record[3],
                    "cadastral": record[4] or "",
                    "exists_end": record[5],
                    "exists_since": record[6],
                    "do_not_live": record[7],
                    "closed": record[5] is not None,
                    "parent_key": "" if record[8] is None else str(record[8]),
                    "number": number,
                    "name": name,
                    "useful_square": record[11],
                    "help_square": record[12],
                    "floor": _clean(record[13]),
                    "levelname": _clean(record[14]),
                    "change_date": dump_date(record[15]),
                    "change_doc": _clean(record[16]),
                    "info": _clean(record[17]),
                    "cadastral_date": dump_date(record[18]),
                    "cadastral_base": _clean(record[19]),
                }
            )
    return rows


def read_history_set(object_keys: list[str]) -> list[dict]:
    if not object_keys or not _raw_ready():
        return []
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = 'saumi_raw' AND table_name = 'documents'
            """
        )
        if cursor.fetchone() is None:
            return []
        cursor.execute(
            """
            SELECT d.id, d.docno, d.docdate, d.doctypes_id, ms.movetype_id, mi.object_id
            FROM saumi_raw.moveitems mi
            JOIN saumi_raw.moveperiods mp ON mp.id = mi.moveperiod_id
            JOIN saumi_raw.movesets ms ON ms.id = mp.moveset_id
            JOIN saumi_raw.docset_members dm
              ON dm.docset_id = COALESCE(mp.docset_id, ms.docset_id)
            JOIN saumi_raw.documents d ON d.id = dm.document_id
            WHERE mi.object_id::text = ANY(%s)
            """,
            [object_keys],
        )
        return [
            history_record(record[0], record[1], record[2], record[3], record[4], record[5])
            for record in cursor.fetchall()
        ]


def read_current_state_set(object_keys: list[str]) -> dict[str, dict]:
    """Последнее открытое движение объекта. Субъекты и лицевые счета не читаются."""
    if not object_keys or not _raw_ready():
        return {}
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = 'saumi_raw' AND table_name = 'moveperiods'
            """
        )
        if cursor.fetchone() is None:
            return {}
        cursor.execute(
            """
            SELECT DISTINCT ON (mi.object_id)
                   mi.object_id, ms.movetype_id, mi.sharepercent, mi.state_id
            FROM saumi_raw.moveitems mi
            JOIN saumi_raw.moveperiods mp ON mp.id = mi.moveperiod_id
            JOIN saumi_raw.movesets ms ON ms.id = mp.moveset_id
            WHERE mi.object_id::text = ANY(%s)
              AND mp.enddate IS NULL
            ORDER BY mi.object_id, mp.sincedate DESC NULLS LAST, mp.id DESC
            """,
            [object_keys],
        )
        found = {}
        for record in cursor.fetchall():
            found[str(record[0])] = {
                "movement_type_id": "" if record[1] is None else str(record[1]),
                "share": "" if record[2] is None else str(record[2]),
                "state_id": "" if record[3] is None else str(record[3]),
            }
        return found
