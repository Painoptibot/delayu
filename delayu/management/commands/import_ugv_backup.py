"""Импорт базы UGV (найм и приватизация) в контур АИС УЖВ.

Источник — восстановленная резервная копия SQL Server. Журналы сайта и
пароли сотрудников не переносятся.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal

import pymssql
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from delayu.models import Subsystem
from delayu.models_uzhv import (
    HousingAppeal,
    HousingCitizen,
    HousingContract,
    HousingPersonalAccount,
    HousingPersonalAccountMember,
    MunicipalBuilding,
    MunicipalPremise,
)

STREET_TYPES = {
    "УЛ": "ул.",
    "ПР": "пр.",
    "ПЕР": "пер.",
    "РЫН": "рын.",
    "СКВ": "скв.",
    "ПОС": "пос.",
    "БУЛ": "бул.",
    "ПЛ": "пл.",
    "ПР-Т": "пр-т",
    "ХУТ": "хут.",
    "В Ч": "в/ч",
    "МКР": "мкр.",
}

VID_TYPE = {
    1: HousingContract.ContractType.SOCIAL,
    2: HousingContract.ContractType.COMMERCIAL,
    3: HousingContract.ContractType.SPECIAL,
    4: HousingContract.ContractType.SPECIAL,
    5: HousingContract.ContractType.SOCIAL,
    6: HousingContract.ContractType.SPECIAL,
    7: HousingContract.ContractType.SPECIAL,
}

SPOUSE_ROLES = {1, 2, 12, 14}
CHILD_ROLES = {3, 4, 15, 16, 26, 29, 35, 39}
OTHER_ROLES = {22}


def clean(value, limit=None):
    if value is None:
        return ""
    text = " ".join(str(value).replace("\x00", " ").split())
    if limit:
        return text[:limit]
    return text


def as_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        found = value.date()
    elif isinstance(value, date):
        found = value
    else:
        return None
    if found.year < 1901 or found.year > 2100:
        return None
    return found


def as_area(value, limit):
    if value is None:
        return None
    number = Decimal(str(value))
    if number <= 0 or number > limit:
        return None
    return number.quantize(Decimal("0.01"))


def as_rooms(value):
    if value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if 1 <= number <= 20:
        return number
    return None


def split_fio(fio):
    parts = clean(fio).split()
    if not parts:
        return "Не указано", "—", ""
    if len(parts) == 1:
        return parts[0][:128], "—", ""
    if len(parts) == 2:
        return parts[0][:128], parts[1][:128], ""
    return parts[0][:128], parts[1][:128], " ".join(parts[2:])[:128]


def member_relation(role_id):
    if role_id == 0:
        return HousingPersonalAccountMember.Relation.HEAD
    if role_id in SPOUSE_ROLES:
        return HousingPersonalAccountMember.Relation.SPOUSE
    if role_id in CHILD_ROLES:
        return HousingPersonalAccountMember.Relation.CHILD
    if role_id in OTHER_ROLES:
        return HousingPersonalAccountMember.Relation.OTHER
    return HousingPersonalAccountMember.Relation.RELATIVE


class Command(BaseCommand):
    help = "Импортирует реестр найма и приватизации из базы UGV"

    def add_arguments(self, parser):
        parser.add_argument("--host", default="127.0.0.1")
        parser.add_argument("--port", default="14333")
        parser.add_argument("--user", default="sa")
        parser.add_argument("--password", required=True)
        parser.add_argument("--database", default="UGV")

    def handle(self, *args, **options):
        subsystem = Subsystem.objects.filter(code="uzhv").first()
        if subsystem is None:
            raise CommandError("Подсистема uzhv не найдена. Сначала выполните seed_uzhv.")
        user = get_user_model().objects.order_by("id").first()
        connection = pymssql.connect(
            server=options["host"],
            port=str(options["port"]),
            user=options["user"],
            password=options["password"],
            database=options["database"],
            charset="cp1251",
        )
        try:
            source = self._load(connection)
        finally:
            connection.close()
        with transaction.atomic():
            stats = self._import(subsystem, user, source)
        self.stdout.write(self.style.SUCCESS(
            "Импорт UGV: "
            f"домов {stats['buildings']}, помещений {stats['premises']}, "
            f"граждан {stats['citizens']}, договоров найма {stats['hire']}, "
            f"дел приватизации {stats['privatization']}, обращений {stats['appeals']}, "
            f"лицевых счетов {stats['accounts']}"
        ))

    def _rows(self, cursor, query):
        cursor.execute(query)
        return list(cursor.fetchall())

    def _load(self, connection):
        cursor = connection.cursor(as_dict=True)
        return {
            "streets": self._rows(cursor, "SELECT ID_STREET, TYPEST, NAME, NAME_SE FROM S_STREET"),
            "okrugs": self._rows(cursor, "SELECT ID, NAME FROM S_OKR"),
            "vidrent": self._rows(cursor, "SELECT ID, NAME FROM S_VIDRENT"),
            "results": self._rows(cursor, "SELECT ID, NAME FROM S_SERVRESULT"),
            "staff": self._rows(cursor, "SELECT ID, FIO FROM SOTR"),
            "re_addr": self._rows(
                cursor,
                """
                SELECT ID, ID_STREET, ID_OKR, HOME, FLAT, ROOM, ADRESS, QT_ROOM,
                       QT_AREA, AMT_AREA, ID_HOMETYPE, ID_DOG, STREET
                FROM RE_ADRREESTR
                """,
            ),
            "re_dog": self._rows(
                cursor,
                """
                SELECT ID, NOM, DAT_REG, BASE_REG, DAT_END, BASE_END, ID_VIDRENT,
                       COMMENT, ID_PARENT
                FROM RE_DOGOVOR
                """,
            ),
            "re_tenant": self._rows(
                cursor,
                "SELECT ID, FIO, COMMENT, ID_ROD, ID_DOG FROM RE_TENANT",
            ),
            "pr_addr": self._rows(
                cursor,
                """
                SELECT ID, ID_STREET, ID_OKR, HOME, FLAT, ROOM, ADRESS, QT_ROOM,
                       QT_AREA, AMT_AREA, ID_HOMETYPE, STREET
                FROM PR_ADRREESTR
                """,
            ),
            "pr_app": self._rows(
                cursor,
                "SELECT ID, FAMIL, IMY, OTCH, BIRTHDAY, COMMENT, ID_ADR FROM PR_APPLICANTS",
            ),
            "pr_serv": self._rows(
                cursor,
                """
                SELECT ID, ID_ADR, DAT_REG, DAT_EX, NOM, ID_SOTR, ID_SERVTYPE, ID_RES,
                       DAT_RES, NOM_RES, COMMENT_RES, ARCH_TOM, ARCH_YEAR, FLAGARCH
                FROM PR_SERVICE
                """,
            ),
            "pr_link": self._rows(cursor, "SELECT ID_SERV, ID_APP FROM PR_SERVAPP"),
        }

    def _import(self, subsystem, user, source):
        streets = {row["ID_STREET"]: row for row in source["streets"]}
        okrugs = {}
        for row in source["okrugs"]:
            name = clean(row["NAME"])
            if name and not name.lower().startswith("неопр"):
                okrugs[row["ID"]] = name
        vidrent = {row["ID"]: clean(row["NAME"]) or "не указан" for row in source["vidrent"]}
        results = {str(row["ID"]): clean(row["NAME"]) for row in source["results"]}
        staff = {row["ID"]: clean(row["FIO"]) for row in source["staff"]}

        buildings = {
            item.address_key: item
            for item in MunicipalBuilding.objects.filter(subsystem=subsystem)
            if item.address_key
        }
        premises = {
            (item.building_id, item.number): item
            for item in MunicipalPremise.objects.filter(building__subsystem=subsystem)
        }
        citizens = {}
        for item in HousingCitizen.objects.filter(subsystem=subsystem):
            citizens[(item.last_name, item.first_name, item.middle_name, item.birth_date, item.reg_address)] = item
        contracts = {
            item.contract_number: item
            for item in HousingContract.objects.filter(subsystem=subsystem)
        }
        accounts = {
            item.account_number: item
            for item in HousingPersonalAccount.objects.filter(subsystem=subsystem)
        }
        accounts_by_premise = {item.premise_id: item for item in accounts.values()}
        members = {
            (item.account_id, " ".join(item.full_name.split()))
            for item in HousingPersonalAccountMember.objects.filter(account__subsystem=subsystem)
        }
        appeals = set(
            HousingAppeal.objects.filter(subsystem=subsystem).values_list("appeal_number", flat=True)
        )

        stats = {
            "buildings": 0,
            "premises": 0,
            "citizens": 0,
            "hire": 0,
            "privatization": 0,
            "appeals": 0,
            "accounts": 0,
        }
        ctx = {
            "subsystem": subsystem,
            "user": user,
            "streets": streets,
            "okrugs": okrugs,
            "buildings": buildings,
            "premises": premises,
            "citizens": citizens,
            "contracts": contracts,
            "accounts": accounts,
            "accounts_by_premise": accounts_by_premise,
            "members": members,
            "stats": stats,
        }

        re_by_dog = {}
        for row in source["re_addr"]:
            re_by_dog.setdefault(row["ID_DOG"], []).append(row)
        tenants_by_dog = {}
        for row in source["re_tenant"]:
            tenants_by_dog.setdefault(row["ID_DOG"], []).append(row)

        for dog in source["re_dog"]:
            self._import_hire(ctx, dog, re_by_dog.get(dog["ID"], []), tenants_by_dog.get(dog["ID"], []), vidrent)

        apps_by_addr = {}
        for row in source["pr_app"]:
            apps_by_addr.setdefault(row["ID_ADR"], []).append(row)
        links_by_serv = {}
        for row in source["pr_link"]:
            links_by_serv.setdefault(row["ID_SERV"], []).append(row["ID_APP"])
        addr_by_id = {row["ID"]: row for row in source["pr_addr"]}
        app_by_id = {row["ID"]: row for row in source["pr_app"]}

        for service in source["pr_serv"]:
            self._import_service(
                ctx,
                service,
                addr_by_id.get(service["ID_ADR"]),
                apps_by_addr.get(service["ID_ADR"], []),
                links_by_serv.get(service["ID"], []),
                app_by_id,
                results,
                staff,
                appeals,
            )
        return stats

    def _building(self, ctx, street_id, home, okr_id, fallback):
        street = self._street(ctx, street_id, fallback)
        home_text = clean(home, 80) or "б/н"
        okrug = ctx["okrugs"].get(okr_id, "")
        address = f"{street}, д. {home_text}"
        if okrug:
            address = f"{address}, {okrug} округ"
        address = address[:500]
        from delayu.services.uzhv_address import parse_house_address

        house = parse_house_address(address)
        address = house.display()
        building = ctx["buildings"].get(house.key)
        if building is None:
            building = MunicipalBuilding.objects.create(
                subsystem=ctx["subsystem"],
                address=address,
                notes="Источник: UGV",
            )
            ctx["buildings"][building.address_key] = building
            ctx["stats"]["buildings"] += 1
        return building

    def _street(self, ctx, street_id, fallback):
        row = ctx["streets"].get(street_id)
        if row is None:
            return clean(fallback, 180) or "адрес не указан"
        raw_type = clean(row.get("TYPEST")).upper()
        type_label = STREET_TYPES.get(raw_type, clean(row.get("TYPEST")).lower())
        name = clean(row.get("NAME")) or clean(row.get("NAME_SE"))
        label = " ".join(part for part in (type_label, name) if part)
        return label or clean(fallback, 180) or "адрес не указан"

    def _premise(self, ctx, building, flat, room, home_type, area, rooms):
        number = self._premise_number(flat, room, home_type)
        key = (building.id, number)
        premise = ctx["premises"].get(key)
        if premise is not None:
            return premise
        premise = MunicipalPremise.objects.create(
            building=building,
            number=number[:32],
            area_sqm=area,
            rooms=rooms,
            status=MunicipalPremise.Status.FREE,
        )
        ctx["premises"][(building.id, premise.number)] = premise
        ctx["stats"]["premises"] += 1
        return premise

    def _premise_number(self, flat, room, home_type):
        flat_text = clean(flat, 20)
        room_text = clean(room, 20)
        if home_type == 2 and room_text:
            number = f"{flat_text}/{room_text}" if flat_text else f"комн. {room_text}"
        elif flat_text:
            number = flat_text
        elif room_text:
            number = f"комн. {room_text}"
        elif home_type == 3:
            number = "дом"
        else:
            number = "б/н"
        return number[:32]

    def _citizen(self, ctx, last_name, first_name, middle_name, birth_date, reg_address):
        last_name = clean(last_name, 128) or "Не указано"
        first_name = clean(first_name, 128) or "—"
        middle_name = clean(middle_name, 128)
        reg_address = clean(reg_address, 500)
        key = (last_name, first_name, middle_name, birth_date, reg_address)
        citizen = ctx["citizens"].get(key)
        if citizen is None:
            citizen = HousingCitizen.objects.create(
                subsystem=ctx["subsystem"],
                last_name=last_name,
                first_name=first_name,
                middle_name=middle_name,
                birth_date=birth_date,
                reg_address=reg_address,
            )
            ctx["citizens"][key] = citizen
            ctx["stats"]["citizens"] += 1
        return citizen

    def _account(self, ctx, premise, number, citizen, opened_at, living, total, active):
        account = ctx["accounts_by_premise"].get(premise.id)
        if account is None:
            account = HousingPersonalAccount.objects.create(
                subsystem=ctx["subsystem"],
                premise=premise,
                account_number=number[:64],
                tenant_citizen=citizen,
                living_area_sqm=living,
                total_area_sqm=total,
                opened_at=opened_at or timezone.localdate(),
                is_active=active,
            )
            ctx["accounts"][account.account_number] = account
            ctx["accounts_by_premise"][premise.id] = account
            ctx["stats"]["accounts"] += 1
        elif account.tenant_citizen_id is None and citizen is not None:
            account.tenant_citizen = citizen
            account.save(update_fields=["tenant_citizen"])
        return account

    def _member(self, ctx, account, full_name, relation, birth_date, registered_from):
        full_name = clean(full_name, 255) or "Не указано"
        key = (account.id, full_name)
        if key in ctx["members"]:
            return
        HousingPersonalAccountMember.objects.create(
            account=account,
            full_name=full_name,
            relation=relation,
            birth_date=birth_date,
            registered_from=registered_from or timezone.localdate(),
        )
        ctx["members"].add(key)

    def _import_hire(self, ctx, dog, addresses, tenants, vidrent):
        number = f"НАЙМ {clean(dog['NOM']) or 'б/н'} #{dog['ID']}"[:64]
        if number in ctx["contracts"]:
            return
        tenants = sorted(tenants, key=lambda row: (0 if row["ID_ROD"] == 0 else 1, row["ID"]))
        head = next((row for row in tenants if row["ID_ROD"] == 0), None)
        if head is None and tenants:
            head = tenants[0]
        premises = []
        for row in addresses:
            building = self._building(ctx, row["ID_STREET"], row["HOME"], row["ID_OKR"], row["STREET"])
            premise = self._premise(
                ctx,
                building,
                row["FLAT"],
                row["ROOM"],
                row["ID_HOMETYPE"],
                as_area(row["AMT_AREA"], Decimal("2000")),
                as_rooms(row["QT_ROOM"]),
            )
            premises.append((row, premise))
        reg_address = ""
        if addresses:
            reg_address = clean(addresses[0]["ADRESS"], 500)
        if head is None:
            citizen = self._citizen(ctx, "Не указано", "—", "", None, reg_address)
            head_name = "Не указано"
        else:
            last_name, first_name, middle_name = split_fio(head["FIO"])
            citizen = self._citizen(ctx, last_name, first_name, middle_name, None, reg_address)
            head_name = clean(head["FIO"], 255)
        signed = as_date(dog["DAT_REG"]) or timezone.localdate()
        ended = as_date(dog["DAT_END"])
        active = ended is None or ended >= timezone.localdate()
        vid_id = dog["ID_VIDRENT"] or 0
        vid_name = vidrent.get(vid_id, "не указан")
        notes = [
            f"ugv:re_dogovor:{dog['ID']}",
            f"Вид договора: {vid_name}",
        ]
        base_reg = clean(dog["BASE_REG"])
        comment = clean(dog["COMMENT"])
        base_end = clean(dog["BASE_END"])
        if base_reg:
            notes.append(f"Основание заключения: {base_reg}")
        if comment:
            notes.append(comment)
        if dog["ID_PARENT"]:
            notes.append(f"Предыдущая запись: {dog['ID_PARENT']}")
        if len(premises) > 1:
            notes.append(f"Связанных помещений: {len(premises)}")
        contract = HousingContract.objects.create(
            subsystem=ctx["subsystem"],
            contract_number=number,
            contract_type=VID_TYPE.get(vid_id, HousingContract.ContractType.SOCIAL),
            citizen=citizen,
            premise=premises[0][1] if premises else None,
            signed_at=signed,
            valid_until=ended,
            is_active=active,
            terminated_at=ended if not active else None,
            termination_reason=base_end[:500],
            notes="\n".join(notes)[:8000],
        )
        ctx["contracts"][number] = contract
        ctx["stats"]["hire"] += 1
        for row, premise in premises:
            if active:
                premise.status = MunicipalPremise.Status.OCCUPIED
                premise.save(update_fields=["status"])
            account = self._account(
                ctx,
                premise,
                f"LS-R-{dog['ID']}" if len(premises) == 1 else f"LS-R-{dog['ID']}-{row['ID']}",
                citizen,
                signed,
                as_area(row["QT_AREA"], Decimal("500")),
                as_area(row["AMT_AREA"], Decimal("2000")),
                active,
            )
            for tenant in tenants:
                last_name, first_name, middle_name = split_fio(tenant["FIO"])
                person = self._citizen(
                    ctx, last_name, first_name, middle_name, None, reg_address
                )
                self._member(
                    ctx,
                    account,
                    person.full_name,
                    member_relation(tenant["ID_ROD"]),
                    None,
                    signed,
                )
            if not tenants:
                self._member(
                    ctx,
                    account,
                    head_name,
                    HousingPersonalAccountMember.Relation.HEAD,
                    None,
                    signed,
                )

    def _import_service(self, ctx, service, address, applicants, linked_ids, app_by_id, results, staff, appeals):
        kind = service["ID_SERVTYPE"] or 1
        if kind == 2:
            self._import_appeal(ctx, service, address, applicants, linked_ids, app_by_id, results, appeals)
            return
        number = f"ПРИВ {clean(service['NOM']) or 'б/н'} #{service['ID']}"[:64]
        if number in ctx["contracts"]:
            return
        premise = None
        reg_address = ""
        living = None
        total = None
        if address is not None:
            building = self._building(
                ctx, address["ID_STREET"], address["HOME"], address["ID_OKR"], address["STREET"]
            )
            premise = self._premise(
                ctx,
                building,
                address["FLAT"],
                address["ROOM"],
                address["ID_HOMETYPE"],
                as_area(address["AMT_AREA"], Decimal("2000")),
                as_rooms(address["QT_ROOM"]),
            )
            reg_address = clean(address["ADRESS"], 500) or f"{building.address}, {premise.number}"
            living = as_area(address["QT_AREA"], Decimal("500"))
            total = as_area(address["AMT_AREA"], Decimal("2000"))
        people = []
        for app_id in linked_ids:
            row = app_by_id.get(app_id)
            if row is not None:
                people.append(row)
        if not people:
            people = list(applicants)
        people.sort(key=lambda row: row["ID"])
        if people:
            primary = people[0]
            citizen = self._citizen(
                ctx,
                primary["FAMIL"],
                primary["IMY"],
                primary["OTCH"],
                as_date(primary["BIRTHDAY"]),
                reg_address,
            )
        else:
            citizen = self._citizen(ctx, "Не указано", "—", "", None, reg_address)
        signed = as_date(service["DAT_REG"]) or timezone.localdate()
        result_code = clean(service["ID_RES"]) or "0"
        result_name = results.get(result_code, result_code)
        archived = bool(service["FLAGARCH"])
        concluded = result_code == "2" and not archived
        refused = result_code in {"1", "3"} or archived
        notes = [
            f"ugv:pr_service:{service['ID']}",
            f"Результат: {result_name}",
        ]
        executed = as_date(service["DAT_EX"])
        decided = as_date(service["DAT_RES"])
        if executed:
            notes.append(f"Дата исполнения: {executed.strftime('%d.%m.%Y')}")
        if service["NOM_RES"]:
            notes.append(f"Номер решения: {clean(service['NOM_RES'])}")
        if service["COMMENT_RES"]:
            notes.append(clean(service["COMMENT_RES"]))
        if service["ARCH_TOM"] or service["ARCH_YEAR"]:
            notes.append(
                f"Архив: том {clean(service['ARCH_TOM'])}, год {clean(service['ARCH_YEAR'])}"
            )
        staff_name = staff.get(service["ID_SOTR"])
        if staff_name:
            notes.append(f"Сотрудник: {staff_name}")
        contract = HousingContract.objects.create(
            subsystem=ctx["subsystem"],
            contract_number=number,
            contract_type=HousingContract.ContractType.PRIVATIZATION,
            citizen=citizen,
            premise=premise,
            signed_at=signed,
            is_active=concluded,
            terminated_at=decided or executed if refused else None,
            termination_reason=(result_name if refused else "")[:500],
            notes="\n".join(notes)[:8000],
        )
        ctx["contracts"][number] = contract
        ctx["stats"]["privatization"] += 1
        if premise is not None and concluded:
            premise.status = MunicipalPremise.Status.OCCUPIED
            premise.save(update_fields=["status"])
        if premise is not None:
            account = self._account(
                ctx,
                premise,
                f"LS-P-{address['ID']}",
                citizen,
                signed,
                living,
                total,
                concluded or not refused,
            )
            for person_row in people:
                person = self._citizen(
                    ctx,
                    person_row["FAMIL"],
                    person_row["IMY"],
                    person_row["OTCH"],
                    as_date(person_row["BIRTHDAY"]),
                    reg_address,
                )
                relation = (
                    HousingPersonalAccountMember.Relation.HEAD
                    if person_row["ID"] == people[0]["ID"]
                    else HousingPersonalAccountMember.Relation.RELATIVE
                )
                self._member(ctx, account, person.full_name, relation, person.birth_date, signed)
        self._remember_privatization_family(ctx, contract, premise, applicants, linked_ids or [row["ID"] for row in people])

    def _remember_privatization_family(self, ctx, contract, premise, applicants, chosen_ids):
        from delayu.services.uzhv_privatization_family import (
            remember_imported_person,
            remember_participation,
        )

        chosen = {int(item) for item in chosen_ids if item}
        members = {}
        for row in applicants:
            member = remember_imported_person(
                subsystem=ctx["subsystem"],
                premise=premise,
                applicant_id=row["ID"],
                last_name=row["FAMIL"],
                first_name=row["IMY"],
                middle_name=row["OTCH"],
                birth_date=as_date(row["BIRTHDAY"]),
                comment=clean(row.get("COMMENT"), 255),
            )
            members[row["ID"]] = member
        for app_id in chosen:
            remember_participation(contract, members.get(app_id))

    def _import_appeal(self, ctx, service, address, applicants, linked_ids, app_by_id, results, appeals):
        if ctx["user"] is None:
            return
        number = f"ОБР {clean(service['NOM']) or 'б/н'} #{service['ID']}"[:64]
        if number in appeals:
            return
        reg_address = clean(address["ADRESS"], 500) if address else ""
        people = [app_by_id[app_id] for app_id in linked_ids if app_id in app_by_id]
        if not people:
            people = list(applicants)
        citizen = None
        if people:
            primary = sorted(people, key=lambda row: row["ID"])[0]
            citizen = self._citizen(
                ctx,
                primary["FAMIL"],
                primary["IMY"],
                primary["OTCH"],
                as_date(primary["BIRTHDAY"]),
                reg_address,
            )
        received = as_date(service["DAT_REG"]) or timezone.localdate()
        result_code = clean(service["ID_RES"]) or "0"
        result_name = results.get(result_code, "")
        if result_code == "4":
            status = HousingAppeal.Status.ANSWERED
            conclusion = HousingAppeal.ConclusionKind.INFO
        elif result_code == "1":
            status = HousingAppeal.Status.CLOSED
            conclusion = HousingAppeal.ConclusionKind.REFUSAL
        elif result_code == "5":
            status = HousingAppeal.Status.CLOSED
            conclusion = HousingAppeal.ConclusionKind.REDIRECT
        elif result_code in {"2", "3"}:
            status = HousingAppeal.Status.CLOSED
            conclusion = HousingAppeal.ConclusionKind.HOUSING
        else:
            status = HousingAppeal.Status.IN_WORK
            conclusion = ""
        subject = "Обращение по приватизации"
        if reg_address:
            subject = f"{subject}: {reg_address}"
        HousingAppeal.objects.create(
            subsystem=ctx["subsystem"],
            appeal_number=number,
            received_at=received,
            due_date=received + timedelta(days=30),
            citizen=citizen,
            subject=subject[:500],
            body=clean(service["COMMENT_RES"]),
            status=status,
            created_by=ctx["user"],
            answer_text=result_name,
            answered_at=as_date(service["DAT_RES"]) or as_date(service["DAT_EX"]),
            conclusion_kind=conclusion,
        )
        appeals.add(number)
        ctx["stats"]["appeals"] += 1
