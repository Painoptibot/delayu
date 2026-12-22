import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

OPS_KINDS = [
    ('egrn_diff', 'Расхождение с ЕГРН'), ('contract_gap', 'Договор без начислений / истёкший'),
    ('actual_use', 'Фактическое пользование'), ('lost_payment', 'Потерянный платёж'),
    ('indexation', 'Индексация к уведомлению'), ('free_fund', 'Свободный объект казны'),
    ('publication', 'Срок публикации торгов'), ('smp_review', 'Перечень МСП: пересмотр'),
    ('control_followup', 'Контроль: предписание / направление'), ('bankruptcy', 'Банкротство контрагента'),
    ('fssp', 'Исполнительное производство'), ('restr_break', 'Срыв графика реструктуризации'),
    ('holder_inv', 'Инвентаризация балансодержателя'), ('cost_mismatch', 'Расхождение стоимости'),
    ('appeal_sla', 'Срыв срока обращения'), ('family_match', 'Подбор ЗУ многодетным'),
    ('esuond', 'Обмен с ЕСУОНД'), ('interagency', 'Межведомственный пакет'),
    ('decision_conflict', 'Конфликт при исполнении решения'), ('no_cadastre', 'Объект без кадастрового номера'),
    ('geo_check', 'Пространственная проверка'),
]


class Migration(migrations.Migration):

    dependencies = [
        ('delayu', '0150_property_ops'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name='propertyopsqueue',
            name='kind',
            field=models.CharField(choices=OPS_KINDS, db_index=True, max_length=24, verbose_name='Вид'),
        ),
        migrations.CreateModel(
            name='PropertyObjectContour',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('geometry', models.JSONField(verbose_name='Геометрия GeoJSON')),
                ('source', models.CharField(choices=[('drawn', 'Нарисован на карте'), ('file', 'Загружен из файла GeoJSON'), ('nspd', 'НСПД (сведения ЕГРН)'), ('inspection', 'Обследование на месте'), ('import', 'Перенос данных')], default='drawn', max_length=16, verbose_name='Источник')),
                ('area_m2', models.DecimalField(decimal_places=1, max_digits=14, verbose_name='Площадь по контуру, кв. м')),
                ('center_lat', models.FloatField(verbose_name='Широта внутренней точки')),
                ('center_lng', models.FloatField(verbose_name='Долгота внутренней точки')),
                ('min_lat', models.FloatField(db_index=True)),
                ('min_lng', models.FloatField(db_index=True)),
                ('max_lat', models.FloatField(db_index=True)),
                ('max_lng', models.FloatField(db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('author', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('object', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='contour', to='delayu.propertyobject')),
            ],
            options={
                'verbose_name': 'Контур объекта на карте',
                'verbose_name_plural': 'Контуры объектов на карте',
            },
        ),
    ]
