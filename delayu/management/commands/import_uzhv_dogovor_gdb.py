"""Договоры передачи в собственность из базы программы «Договор» (Firebird)."""
from datetime import date

import fdb
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Q

from delayu.models import Subsystem
from delayu.models_uzhv import HousingCitizen, HousingContract

SOURCE = "dogovor1"


def split_fio(value: str) -> tuple[str, str, str]:
    parts = [part for part in (value or "").split() if part]
    if not parts:
        return "", "", ""
    if len(parts) == 1:
        return parts[0][:128], "", ""
    if len(parts) == 2:
        return parts[0][:128], parts[1][:128], ""
    return parts[0][:128], parts[1][:128], " ".join(parts[2:])[:128]


def usable_date(value):
    if not isinstance(value, date):
        return None
    if value.year < 1900 or value.year > 2100:
        return None
    return value


class Command(BaseCommand):
    help = "Загружает договоры из восстановленной базы DOGOVOR1 (Firebird 2.5)"

    def add_arguments(self, parser):
        parser.add_argument("database")
        parser.add_argument("--client", required=True)

    def handle(self, *args, **options):
        subsystem = Subsystem.objects.filter(code="uzhv").first()
        if subsystem is None:
            raise CommandError("Подсистема uzhv не найдена.")
        self._ensure_subject_column()
        fdb.load_api(options["client"])
        con = fdb.connect(
            dsn=options["database"],
            user="SYSDBA",
            password="masterkey",
            charset="WIN1251",
        )
        try:
            dogs = self._dogs(con)
            people = self._people(con)
        finally:
            con.close()
        created = updated = skipped = 0
        with transaction.atomic():
            citizens = {}
            for dog in dogs:
                parties = people.get(dog["iddog"], [])
                if not parties:
                    skipped += 1
                    continue
                citizen = self._citizen(subsystem, parties[0], citizens)
                if citizen is None:
                    skipped += 1
                    continue
                marker = f"{SOURCE}:{dog['iddog']}"
                number = self._number(subsystem, dog, marker)
                signed = dog["signed"] if isinstance(dog["signed"], date) else dog["registered"]
                if not isinstance(signed, date):
                    skipped += 1
                    continue
                extra = [name for name in parties[1:] if name]
                notes = marker
                if extra:
                    notes += "\nСтороны: " + "; ".join(extra)
                contract, was_created = HousingContract.objects.update_or_create(
                    subsystem=subsystem,
                    contract_number=number,
                    defaults={
                        "contract_type": HousingContract.ContractType.PRIVATIZATION,
                        "citizen": citizen,
                        "signed_at": signed,
                        "is_active": dog["status"] not in (2, 3),
                        "subject": (dog["subject"] or "")[:4000],
                        "notes": notes,
                    },
                )
                if not was_created and marker not in (contract.notes or ""):
                    contract.notes = notes
                    contract.subject = (dog["subject"] or "")[:4000]
                    contract.save(update_fields=["notes", "subject"])
                if was_created:
                    created += 1
                else:
                    updated += 1
        self.stdout.write(self.style.SUCCESS(
            f"Создано {created}, обновлено {updated}, без стороны {skipped}."
        ))

    def _ensure_subject_column(self):
        table = HousingContract._meta.db_table
        with connection.cursor() as cursor:
            columns = {col.name for col in connection.introspection.get_table_description(cursor, table)}
        if "subject" in columns:
            return
        with connection.schema_editor() as editor:
            editor.add_field(HousingContract, HousingContract._meta.get_field("subject"))

    def _dogs(self, con):
        cursor = con.cursor()
        cursor.execute(
            """
            SELECT IDDOG, TRIM(NODOG), DADOG, DATREGDOG, FULLNAME, ISPOLN
            FROM DOG
            """
        )
        rows = []
        for iddog, number, signed, registered, subject, status in cursor.fetchall():
            rows.append({
                "iddog": int(iddog),
                "number": (number or "").strip(),
                "signed": signed,
                "registered": registered,
                "subject": " ".join((subject or "").split()),
                "status": int(status or 0),
            })
        return rows

    def _people(self, con):
        cursor = con.cursor()
        cursor.execute(
            """
            SELECT IDDOG, NN, NAMEUCH
            FROM UCH_DOG
            WHERE NAMEUCH IS NOT NULL
            ORDER BY IDDOG, NN
            """
        )
        grouped = {}
        for iddog, _nn, name in cursor.fetchall():
            clean = " ".join((name or "").split())
            if not clean:
                continue
            grouped.setdefault(int(iddog), []).append(clean[:255])
        return grouped

    def _citizen(self, subsystem, name, cache):
        last, first, middle = split_fio(name)
        if not last:
            return None
        key = (last, first, middle)
        if key in cache:
            return cache[key]
        citizen = HousingCitizen.objects.filter(
            subsystem=subsystem,
            last_name=last,
            first_name=first,
            middle_name=middle,
        ).first()
        if citizen is None:
            citizen = HousingCitizen.objects.create(
                subsystem=subsystem,
                last_name=last,
                first_name=first,
                middle_name=middle,
            )
        cache[key] = citizen
        return citizen

    def _number(self, subsystem, dog, marker):
        existing = self._by_marker(subsystem, marker)
        if existing:
            return existing.contract_number
        year = None
        signed = usable_date(dog["signed"]) or usable_date(dog["registered"])
        if signed:
            year = signed.year
        base = dog["number"] or str(dog["iddog"])
        number = f"{base}/{year}" if year else f"{base}/d{dog['iddog']}"
        taken = HousingContract.objects.filter(subsystem=subsystem, contract_number=number).exclude(
            pk=existing.pk if existing else None
        ).exists()
        if taken:
            number = f"{base}/{year or 'd'}-d{dog['iddog']}"
        return number[:64]

    def _by_marker(self, subsystem, marker):
        return HousingContract.objects.filter(subsystem=subsystem).filter(
            Q(notes=marker) | Q(notes__startswith=marker + "\n")
        ).first()
