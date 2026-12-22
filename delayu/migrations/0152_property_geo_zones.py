import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('delayu', '0151_property_geo'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='propertyobjectcontour',
            name='length_m',
            field=models.DecimalField(decimal_places=1, default=0, max_digits=12, verbose_name='Длина трассы, м'),
        ),
        migrations.CreateModel(
            name='PropertyGeoZone',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('zouit', 'Зона с особыми условиями использования территории'), ('protected', 'Охранная зона инженерных сетей'), ('flood', 'Зона затопления, подтопления'), ('heritage', 'Зона охраны объекта культурного наследия'), ('other', 'Иная зона')], default='zouit', max_length=16, verbose_name='Вид зоны')),
                ('name', models.CharField(max_length=255, verbose_name='Наименование')),
                ('basis', models.CharField(blank=True, max_length=255, verbose_name='Основание')),
                ('geometry', models.JSONField(verbose_name='Геометрия GeoJSON')),
                ('area_m2', models.DecimalField(decimal_places=1, max_digits=16, verbose_name='Площадь, кв. м')),
                ('min_lat', models.FloatField(db_index=True)),
                ('min_lng', models.FloatField(db_index=True)),
                ('max_lat', models.FloatField(db_index=True)),
                ('max_lng', models.FloatField(db_index=True)),
                ('is_active', models.BooleanField(default=True, verbose_name='Действует')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('author', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('subsystem', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='property_geo_zones', to='delayu.subsystem')),
            ],
            options={
                'verbose_name': 'Зона с особыми условиями',
                'verbose_name_plural': 'Зоны с особыми условиями',
                'ordering': ('name', 'pk'),
            },
        ),
    ]
