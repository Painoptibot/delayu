"""Возвращает семью адреса и галочки услуги из базы UGV.

Лицевой счёт для этого не используется: там люди разных услуг уже смешаны.
Источник — PR_APPLICANTS и PR_SERVAPP.
"""
import re

import pymssql
from django.core.management.base import BaseCommand, CommandError

from delayu.models import Subsystem
from delayu.models_uzhv import HousingContract, HousingPersonalAccount
from delayu.services.uzhv_privatization_family import remember_imported_person, remember_participation


class Command(BaseCommand):
    help = "Восстанавливает семью приватизации и состав услуг из базы UGV"

    def add_arguments(self, parser):
        parser.add_argument("--host", default="127.0.0.1")
        parser.add_argument("--port", default="14333")
        parser.add_argument("--user", default="sa")
        parser.add_argument("--password", required=True)
        parser.add_argument("--database", default="UGV")

    def handle(self, *args, **options):
        subsystem = Subsystem.objects.filter(code="uzhv").first()
        if subsystem is None:
            raise CommandError("Подсистема uzhv не найдена.")
        connection = pymssql.connect(
            server=options["host"],
            port=str(options["port"]),
            user=options["user"],
            password=options["password"],
            database=options["database"],
            charset="cp1251",
        )
        try:
            cursor = connection.cursor(as_dict=True)
            cursor.execute(
                "SELECT ID, FAMIL, IMY, OTCH, BIRTHDAY, COMMENT, ID_ADR FROM PR_APPLICANTS"
            )
            applicants = list(cursor.fetchall())
            cursor.execute("SELECT ID, ID_ADR FROM PR_SERVICE")
            services = list(cursor.fetchall())
            cursor.execute("SELECT ID_SERV, ID_APP FROM PR_SERVAPP")
            links = list(cursor.fetchall())
        finally:
            connection.close()

        premise_by_address = {}
        for account in HousingPersonalAccount.objects.filter(
            subsystem=subsystem, account_number__startswith="LS-P-"
        ).only("account_number", "premise_id"):
            tail = account.account_number.removeprefix("LS-P-")
            if tail.isdigit():
                premise_by_address[int(tail)] = account.premise_id
        contract_by_service = {}
        for contract in HousingContract.objects.filter(
            subsystem=subsystem, contract_type="privatization", notes__contains="ugv:pr_service:"
        ).only("id", "notes", "premise_id"):
            match = re.search(r"ugv:pr_service:(\d+)", contract.notes or "")
            if match:
                contract_by_service[int(match.group(1))] = contract
        for service in services:
            contract = contract_by_service.get(service["ID"])
            if contract and contract.premise_id and service["ID_ADR"] not in premise_by_address:
                premise_by_address[service["ID_ADR"]] = contract.premise_id

        premise_objects = {}
        if premise_by_address:
            from delayu.models_uzhv import MunicipalPremise

            premise_objects = {
                item.pk: item
                for item in MunicipalPremise.objects.filter(pk__in=set(premise_by_address.values()))
            }
        members = {}
        for row in applicants:
            premise = premise_objects.get(premise_by_address.get(row["ID_ADR"]))
            members[row["ID"]] = remember_imported_person(
                subsystem=subsystem,
                premise=premise,
                applicant_id=row["ID"],
                last_name=row["FAMIL"],
                first_name=row["IMY"],
                middle_name=row["OTCH"],
                birth_date=row["BIRTHDAY"],
                comment=(row.get("COMMENT") or "")[:255],
            )

        restored = 0
        for link in links:
            contract = contract_by_service.get(link["ID_SERV"])
            member = members.get(link["ID_APP"])
            if contract is None or member is None:
                continue
            remember_participation(contract, member)
            restored += 1
        self.stdout.write(self.style.SUCCESS(
            f"Заявителей {len(applicants)}, галочек {restored}, "
            f"договоров {len(contract_by_service)}"
        ))
