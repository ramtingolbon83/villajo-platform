from django.apps import AppConfig


class PropertiesConfig(AppConfig):
    name = "properties"
    verbose_name = "مدیریت اقامتگاه ها"

    def ready(self):
        from . import signals  # noqa: F401
