from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0120_contract_subject"),
    ]

    operations = [
        migrations.AddField(
            model_name="housingcontract",
            name="basis",
            field=models.CharField(
                blank=True,
                choices=[
                    ("decree", "Постановление администрации муниципального образования город Краснодар"),
                    ("court", "Решение суда"),
                    ("warrant", "Ордер"),
                ],
                max_length=16,
                verbose_name="Основание",
            ),
        ),
        migrations.AddField(
            model_name="housingcontract",
            name="basis_details",
            field=models.CharField(
                blank=True,
                help_text="Номер и дата постановления, решения суда или ордера.",
                max_length=255,
                verbose_name="Реквизиты основания",
            ),
        ),
        migrations.AddField(
            model_name="housingcontract",
            name="predecessor",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="successors",
                to="delayu.housingcontract",
                verbose_name="Продолжает договор",
            ),
        ),
        migrations.AddField(
            model_name="housingcontract",
            name="incoming_number",
            field=models.CharField(blank=True, max_length=64, verbose_name="Входящий номер"),
        ),
        migrations.AddField(
            model_name="housingcontract",
            name="mfc_number",
            field=models.CharField(blank=True, max_length=64, verbose_name="Номер МФЦ"),
        ),
        migrations.AddField(
            model_name="housingcontract",
            name="received_on",
            field=models.DateField(blank=True, null=True, verbose_name="Дата поступления"),
        ),
        migrations.AddField(
            model_name="housingcontract",
            name="execution_on",
            field=models.DateField(blank=True, null=True, verbose_name="Дата исполнения"),
        ),
        migrations.AddField(
            model_name="housingcontract",
            name="application_status",
            field=models.CharField(
                blank=True,
                choices=[
                    ("review", "Рассмотрение"),
                    ("refusal", "Отказ"),
                    ("contract", "Договор"),
                ],
                max_length=16,
                verbose_name="Результат заявления",
            ),
        ),
        migrations.AddField(
            model_name="housingcontract",
            name="contract_requisites",
            field=models.CharField(
                blank=True,
                help_text="Номер и дата, когда результат заявления — договор.",
                max_length=255,
                verbose_name="Реквизиты договора",
            ),
        ),
    ]
