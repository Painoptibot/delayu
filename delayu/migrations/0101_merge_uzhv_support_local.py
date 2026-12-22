"""Local merge only. Do not deploy: 0098 is not on production."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("delayu", "0098_contour_api_and_calls"),
        ("delayu", "0102_merge_stand_license"),
    ]

    operations = []
