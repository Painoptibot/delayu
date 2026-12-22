"""Учётные записи ответственных из письма УЖВ и их роли."""
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from delayu.models import Subsystem
from delayu.services.uzhv_letter_staff import LETTER_STAFF, provision_letter_staff


class Command(BaseCommand):
    help = "Создать сотрудников из письма УЖВ и назначить роли контуров"

    def handle(self, *args, **options):
        subsystem = Subsystem.objects.filter(code="uzhv").first()
        if not subsystem:
            raise CommandError("Подсистема uzhv не найдена. Сначала: python manage.py seed_uzhv")
        call_command("sync_uzhv_role_permissions", verbosity=0)
        created = set(provision_letter_staff(subsystem))
        for row in LETTER_STAFF:
            username, _email, first_name, last_name, middle_name, _phone, position, _code, dept, _pos, role = row
            marker = "создан" if username in created else "обновлён"
            unit = f", {dept}" if dept else ""
            self.stdout.write(
                f"  {username} / {username} — {last_name} {first_name} {middle_name}, "
                f"{position}{unit}, роль {role} ({marker})"
            )
        self.stdout.write(self.style.SUCCESS(f"Сотрудников письма: {len(LETTER_STAFF)}"))
