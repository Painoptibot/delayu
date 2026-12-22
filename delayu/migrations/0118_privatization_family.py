import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0117_backlog_vote"),
    ]

    operations = [
        migrations.CreateModel(
            name="PrivatizationFamilyMember",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("ugv_applicant_id", models.PositiveIntegerField(blank=True, null=True, unique=True, verbose_name="ID заявителя UGV")),
                ("last_name", models.CharField(max_length=128, verbose_name="Фамилия")),
                ("first_name", models.CharField(blank=True, max_length=128, verbose_name="Имя")),
                ("middle_name", models.CharField(blank=True, max_length=128, verbose_name="Отчество")),
                ("birth_date", models.DateField(blank=True, null=True, verbose_name="Дата рождения")),
                ("comment", models.CharField(blank=True, max_length=255, verbose_name="Комментарий")),
                (
                    "premise",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="privatization_family",
                        to="delayu.municipalpremise",
                        verbose_name="Помещение",
                    ),
                ),
                (
                    "subsystem",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="privatization_family",
                        to="delayu.subsystem",
                    ),
                ),
            ],
            options={
                "verbose_name": "Член семьи адреса (приватизация)",
                "verbose_name_plural": "Семья адреса (приватизация)",
                "ordering": ["last_name", "first_name", "birth_date"],
            },
        ),
        migrations.CreateModel(
            name="PrivatizationServiceParticipant",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "contract",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="service_participants",
                        to="delayu.housingcontract",
                    ),
                ),
                (
                    "member",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="participations",
                        to="delayu.privatizationfamilymember",
                    ),
                ),
            ],
            options={
                "verbose_name": "Участник услуги приватизации",
                "verbose_name_plural": "Участники услуги приватизации",
                "constraints": [
                    models.UniqueConstraint(
                        fields=("contract", "member"),
                        name="privatization_service_participant_unique",
                    )
                ],
            },
        ),
    ]
