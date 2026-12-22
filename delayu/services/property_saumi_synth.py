"""Синтетическая выгрузка SAUMI для отладки и замеров переноса (структура — по mapping.json)."""

from __future__ import annotations

import csv
import hashlib
import random
from datetime import date, timedelta
from pathlib import Path

STREETS = ("Красная", "Северная", "Ставропольская", "Уральская", "Мира", "Садовая", "Длинная", "Кубанская Набережная",
           "Тургенева", "Московская", "Ростовское шоссе", "Селезнёва", "Бабушкина", "Митрофана Седина")
OBJECT_MIX = (("ЗУ", 35), ("ЗД", 12), ("СООР", 8), ("ПОМ", 25), ("ДВИЖ", 12), ("ТС", 4), ("ОНС", 2), ("АКЦ", 1),
              ("ДОЛЯ_УК", 1))
SUBSECTION = {"ЗУ": "1.1", "ЗД": "1.2", "СООР": "1.2", "ОНС": "1.2", "ПОМ": "1.3", "ДВИЖ": "2.3", "ТС": "2.3",
              "АКЦ": "2.1", "ДОЛЯ_УК": "2.2"}
NAMES = {"ЗУ": "Земельный участок", "ЗД": "Нежилое здание", "СООР": "Сооружение", "ОНС": "Объект незавершённого строительства",
         "ПОМ": "Нежилое помещение", "ДВИЖ": "Оборудование", "ТС": "Автомобиль", "АКЦ": "Пакет акций АО",
         "ДОЛЯ_УК": "Доля в уставном капитале ООО"}
REAL = {"ЗУ", "ЗД", "СООР", "ОНС", "ПОМ"}
LIVE = "ДЕЙСТВ"


def _inn(rng: random.Random, length: int) -> str:
    return "23" + "".join(str(rng.randint(0, 9)) for _ in range(length - 2))


def _d(day: date | None) -> str:
    return day.strftime("%d.%m.%Y") if day else ""


def _money(value: float) -> str:
    return f"{value:.2f}".replace(".", ",")


def generate(out: str | Path, *, objects: int = 2000, seed: int = 1, defects: bool = False, transition: date | None = None) -> dict:
    """Пишет CSV-таблицы (cp1251, «;») и каталог files/. Возвращает число строк по таблицам."""
    rng = random.Random(seed)
    root = Path(out)
    (root / "files").mkdir(parents=True, exist_ok=True)
    transition = transition or date(2027, 1, 1)
    tables: dict[str, list[list]] = {}

    holders = max(10, objects // 400)
    tenants = max(20, objects // 40)
    subjects = [["SUBJ_ID", "SUBJ_TYPE", "FULL_NAME", "SHORT_NAME", "INN", "KPP", "OGRN", "ADDR_LEGAL", "ADDR_POST",
                 "PHONE", "IS_HOLDER"]]
    subjects.append(["1", "МО", "Муниципальное образование город Краснодар", "МО г. Краснодар", "2310000001",
                     "231001001", "1022301606799", "г. Краснодар, ул. Красная, 122", "", "", "0"])
    for i in range(2, 2 + holders):
        kind = "МУП" if i % 2 else "МКУ"
        subjects.append([str(i), "ЮЛ", f"{kind} «Городская служба № {i}»", f"{kind} ГС-{i}", _inn(rng, 10), "231001001",
                         "", f"г. Краснодар, ул. {rng.choice(STREETS)}, {rng.randint(1, 200)}", "", "", "1"])
    first_tenant = 2 + holders
    for i in range(first_tenant, first_tenant + tenants):
        if i % 5 == 0:
            subjects.append([str(i), "ИП", f"ИП Арендатор {i}", "", _inn(rng, 12), "", "",
                             f"г. Краснодар, ул. {rng.choice(STREETS)}, {rng.randint(1, 200)}", "", "", "0"])
        else:
            subjects.append([str(i), "ЮЛ", f"ООО «Арендатор {i}»", f"ООО «А-{i}»", _inn(rng, 10), "231001001", "",
                             f"г. Краснодар, ул. {rng.choice(STREETS)}, {rng.randint(1, 200)}", "", "", "0"])
    tables["SUBJECTS"] = subjects

    kinds = [k for k, w in OBJECT_MIX for _ in range(w)]
    obj_rows = [["OBJ_ID", "REG_NUM", "OBJ_TYPE", "NAME", "ADDRESS", "CAD_NUM", "OKTMO", "OKOF", "PURPOSE", "AREA",
                 "LEN_M", "IN_KAZNA", "DATE_IN", "DATE_OUT", "DATE_CHANGE", "HOLDER_ID", "PARENT_ID", "YEAR_BUILT",
                 "FLOORS", "LAND_CAT", "INV_NUM"]]
    history = [["HIST_ID", "OBJ_ID", "DATE_FROM", "NAME", "ADDRESS", "CAD_NUM", "PURPOSE", "AREA", "REASON"]]
    rights = [["RIGHT_ID", "OBJ_ID", "SUBJ_ID", "RIGHT_TYPE", "SHARE", "EGRN_NUM", "EGRN_DATE", "DATE_FROM", "DATE_TO"]]
    values = [["VAL_ID", "OBJ_ID", "VAL_TYPE", "AMOUNT", "DEPREC", "VAL_DATE"]]
    files = [["FILE_ID", "OBJ_ID", "FILE_PATH", "TITLE", "FILE_TYPE", "SHA256"]]
    counters: dict[str, int] = {}
    buildings, premises, lands = [], [], []
    hist_id = right_id = value_id = file_id = 0
    for oid in range(1, objects + 1):
        kind = rng.choice(kinds)
        sub = SUBSECTION[kind]
        counters[sub] = counters.get(sub, 0) + 1
        included = date(2005, 1, 1) + timedelta(days=rng.randint(0, 7000))
        excluded = included + timedelta(days=rng.randint(30, 2000)) if rng.random() < 0.04 else None
        if excluded and excluded >= transition:
            excluded = None
        address = f"г. Краснодар, ул. {rng.choice(STREETS)}, {rng.randint(1, 250)}"
        cad = f"23:43:{rng.randint(100000, 999999):07d}:{oid}" if kind in REAL else ""
        area = round(rng.uniform(15, 5000), 2) if kind in REAL else None
        holder = str(rng.randint(2, 1 + holders))
        in_treasury = kind in ("ЗУ", "ПОМ") and rng.random() < 0.6
        changed = None
        name = f"{NAMES[kind]} № {oid}"
        if rng.random() < 0.25 and not excluded:
            changed = included + timedelta(days=rng.randint(200, 4000))
            if changed >= transition:
                changed = None
        parent = ""
        if kind == "ЗД":
            buildings.append(oid)
        elif kind == "ПОМ":
            premises.append(oid)
            if buildings and rng.random() < 0.5:
                parent = str(rng.choice(buildings))
        elif kind == "ЗУ":
            lands.append(oid)
        obj_rows.append([
            str(oid), f"{sub}-{counters[sub]:06d}", kind, name, address, cad, "03701000", "", "",
            _money(area) if area else "", "", "1" if in_treasury else "0", _d(included), _d(excluded), _d(changed),
            holder, parent, str(rng.randint(1950, 2020)) if kind in ("ЗД", "СООР", "ТС", "ДВИЖ") else "",
            str(rng.randint(1, 12)) if kind == "ЗД" else "", "НП" if kind == "ЗУ" else "",
            f"ИНВ-{oid}" if kind in ("ЗД", "СООР", "ДВИЖ") else "",
        ])
        if changed:
            hist_id += 1
            old_area = round(area * rng.uniform(0.8, 1.2), 2) if area else None
            history.append([str(hist_id), str(oid), _d(included), f"{name} (прежн.)", address, cad, "",
                            _money(old_area) if old_area else "", "Уточнение характеристик"])
        right_id += 1
        if in_treasury:
            rights.append([str(right_id), str(oid), "1", "СОБ", "", f"23:43-{oid}/2010", _d(included), _d(included), ""])
        else:
            rights.append([str(right_id), str(oid), holder, "ХВ" if int(holder) % 2 else "ОУ", "", "", "",
                           _d(included), _d(excluded)])
        if kind in REAL or kind in ("ДВИЖ", "ТС"):
            value_id += 1
            amount = round(rng.uniform(10_000, 50_000_000), 2)
            values.append([str(value_id), str(oid), "БАЛ", _money(amount), _money(amount * 0.3), _d(included)])
        if kind == "ЗУ":
            value_id += 1
            values.append([str(value_id), str(oid), "КАД", _money(rng.uniform(100_000, 90_000_000)), "", "01.01.2023"])
        if oid % 100 == 0:
            file_id += 1
            content = f"Скан технического паспорта объекта {oid}\n".encode()
            rel = f"{oid // 1000:03d}/obj_{oid}.txt"
            (root / "files" / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / "files" / rel).write_bytes(content)
            files.append([str(file_id), str(oid), rel, f"Техпаспорт {oid}", "ТП", hashlib.sha256(content).hexdigest()])
    tables.update(OBJECTS=obj_rows, OBJECT_HISTORY=history, RIGHTS=rights, OBJECT_VALUES=values, FILES=files)

    contracts = [["DOG_ID", "DOG_NUM", "DOG_DATE", "DOG_TYPE", "STATUS", "LESSOR_ID", "TENANT_ID", "DATE_FROM", "DATE_TO",
                  "DATE_TERM", "PURPOSE", "EGRN_NUM", "YEAR_SUM", "PAY_PERIOD", "PAY_DAY", "KBK", "OKTMO"]]
    links = [["DO_ID", "DOG_ID", "OBJ_ID", "AREA"]]
    saldo = [["SALDO_ID", "DOG_ID", "KBK", "DEBT", "PENI"]]
    count = max(5, objects // 200)
    live = 0
    for did in range(1, count + 1):
        land = bool(lands) and (did % 3 == 0 or not premises)
        obj = rng.choice(lands if land else premises) if (lands or premises) else None
        if obj is None:
            break
        kind = "АР_ЗУ" if land else "АР_КАЗНА"
        if did % 17 == 0:
            kind = "СЕРВ"
        start = date(2015, 1, 1) + timedelta(days=rng.randint(0, 3000))
        end = start + timedelta(days=365 * rng.randint(3, 15))
        roll = rng.random()
        status = LIVE if roll < 0.75 else ("РАСТ" if roll < 0.9 else "ЗАКРЫТ")
        term = start + timedelta(days=rng.randint(200, 1500)) if status == "РАСТ" else None
        if status == "ЗАКРЫТ":
            end = min(end, transition - timedelta(days=rng.randint(30, 900)))
        kbk = "92311105024040000120" if land else "92311105074040000120"
        tenant = str(rng.randint(first_tenant, first_tenant + tenants - 1))
        contracts.append([str(did), f"{'З' if land else 'А'}-{did}/{start.year}", _d(start - timedelta(days=10)), kind,
                          status, "1", tenant, _d(start), _d(end), _d(term), "Размещение офиса" if not land else "",
                          "", _money(rng.uniform(12_000, 2_400_000)), "К" if kind == "СЕРВ" else "М",
                          str(rng.choice((10, 15, 25))), kbk, "03701000"])
        links.append([str(did), str(did), str(obj), ""])
        if status == LIVE:
            live += 1
            roll = {1: 0.7, 2: 0.95}.get(live, rng.random())
            debt = 0.0 if roll < 0.55 else (rng.uniform(1_000, 400_000) if roll < 0.9 else -rng.uniform(500, 50_000))
            peni = rng.uniform(10, 30_000) if debt > 0 and rng.random() < 0.7 else 0.0
            saldo.append([str(did), str(did), kbk, _money(debt), _money(peni)])
    tables.update(CONTRACTS=contracts, CONTRACT_OBJECTS=links, SALDO=saldo)

    if defects:
        tables["OBJECTS"].append([str(objects + 1), "", "НЛО", "Неизвестный вид", "", "", "", "", "", "", "", "0",
                                  "01.01.2010", "", "", "", "", "", "", "", ""])
        tables["OBJECTS"].append([str(objects + 2), "", "ЗУ", "Участок без даты", "", "23:43:12", "", "", "", "", "",
                                  "0", "", "", "", "", "", "", "", "", ""])
        tables["RIGHTS"].append([str(right_id + 1), str(objects + 99), "1", "СОБ", "", "", "", "01.01.2010", ""])
        tables["CONTRACTS"].append([str(count + 1), "Б-1", "32.13.2020", "АР_КАЗНА", LIVE, "1", "999999", "01.01.2020",
                                    "", "", "", "", "1000", "М", "10", "", ""])

    for name, rows in tables.items():
        with (root / f"{name}.csv").open("w", encoding="cp1251", newline="") as fh:
            csv.writer(fh, delimiter=";").writerows(rows)
    return {name: len(rows) - 1 for name, rows in tables.items()}
