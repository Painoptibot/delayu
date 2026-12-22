"""Оставить сотрудникам контура имущества доступ только к этому контуру."""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from delayu.models import SubsystemMembership

User = get_user_model()


class Command(BaseCommand):
    help = "Снимает у пользователей контура имущества членство в других контурах"

    def handle(self, *args, **options):
        user_ids = (
            SubsystemMembership.objects.filter(subsystem__industry_template="property")
            .exclude(user__is_superuser=True)
            .values_list("user_id", flat=True)
            .distinct()
        )
        removed = 0
        for user in User.objects.filter(pk__in=user_ids, is_superuser=False):
            extra = SubsystemMembership.objects.filter(user=user).exclude(
                subsystem__industry_template="property"
            )
            count = extra.count()
            if count:
                extra.delete()
                removed += count
            keep = SubsystemMembership.objects.filter(
                user=user, subsystem__industry_template="property"
            )
            if keep.exists() and not keep.filter(is_default=True).exists():
                first = keep.order_by("pk").first()
                first.is_default = True
                first.save(update_fields=["is_default"])
            if user.is_staff:
                user.is_staff = False
                user.save(update_fields=["is_staff"])
            self.stdout.write(f"{user.username}: контур имущества")
        self.stdout.write(self.style.SUCCESS(f"снято чужих членств: {removed}"))
