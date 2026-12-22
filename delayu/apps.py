from django.apps import AppConfig


class DelayuConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "delayu"
    verbose_name = "Платформа ДелаЮ"

    def ready(self):
        from delayu.converters import register_fuel_converters
        from delayu.signals_uzhv_mpa import connect
        from delayu.signals_uzhv_saumi import connect as connect_saumi

        register_fuel_converters()
        connect()
        connect_saumi()
