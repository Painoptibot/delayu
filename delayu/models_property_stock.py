"""P21. Складской учёт материальных запасов и движимого имущества."""

from django.conf import settings
from django.db import models


class PropertyWarehouse(models.Model):
    class Kind(models.TextChoices):
        TREASURY = "treasury", "Склад казны"
        HOLDER = "holder", "Склад балансодержателя"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="+")
    code = models.CharField("Код", max_length=32)
    name = models.CharField("Наименование", max_length=255)
    kind = models.CharField("Вид", max_length=16, choices=Kind.choices, default=Kind.HOLDER)
    address = models.CharField("Адрес", max_length=512, blank=True)
    holder = models.ForeignKey(
        "PropertySubject", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        verbose_name="Балансодержатель",
    )
    is_active = models.BooleanField("Действует", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name",)
        constraints = [models.UniqueConstraint(fields=["subsystem", "code"], name="prop_warehouse_code_uniq")]
        verbose_name = "Склад"
        verbose_name_plural = "Склады"

    def __str__(self):
        return self.name


class PropertyStockItem(models.Model):
    class Category(models.TextChoices):
        MATERIAL = "material", "Материальные запасы"
        MOVABLE = "movable", "Движимое имущество"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="+")
    code = models.CharField("Код", max_length=32)
    name = models.CharField("Наименование", max_length=255)
    unit = models.CharField("Единица", max_length=32, default="шт")
    category = models.CharField("Категория", max_length=16, choices=Category.choices, default=Category.MATERIAL)
    is_active = models.BooleanField("Действует", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name",)
        constraints = [models.UniqueConstraint(fields=["subsystem", "code"], name="prop_stock_item_code_uniq")]
        verbose_name = "Номенклатура склада"
        verbose_name_plural = "Номенклатура склада"

    def __str__(self):
        return f"{self.code} — {self.name}"


class PropertyStockDocument(models.Model):
    class Kind(models.TextChoices):
        RECEIPT = "receipt", "Поступление"
        ISSUE = "issue", "Отпуск"
        TRANSFER = "transfer", "Перемещение"
        WRITEOFF = "writeoff", "Списание"
        INVENTORY = "inventory", "Инвентаризация"

    class Status(models.TextChoices):
        DRAFT = "draft", "Черновик"
        POSTED = "posted", "Проведён"

    subsystem = models.ForeignKey("Subsystem", on_delete=models.CASCADE, related_name="+")
    number = models.CharField("Номер", max_length=32)
    kind = models.CharField("Вид", max_length=16, choices=Kind.choices)
    status = models.CharField("Статус", max_length=16, choices=Status.choices, default=Status.DRAFT)
    date = models.DateField("Дата")
    warehouse = models.ForeignKey(
        PropertyWarehouse, on_delete=models.PROTECT, related_name="documents", verbose_name="Склад",
    )
    warehouse_to = models.ForeignKey(
        PropertyWarehouse, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        verbose_name="Склад-получатель",
    )
    basis = models.CharField("Документ-основание", max_length=255, blank=True)
    note = models.CharField("Примечание", max_length=512, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="Автор",
    )
    posted_at = models.DateTimeField("Проведён", null=True, blank=True)
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="Провёл",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-date", "-pk")
        constraints = [models.UniqueConstraint(fields=["subsystem", "number"], name="prop_stock_doc_number_uniq")]
        verbose_name = "Складской документ"
        verbose_name_plural = "Складские документы"

    def __str__(self):
        return self.number


class PropertyStockLine(models.Model):
    document = models.ForeignKey(PropertyStockDocument, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(PropertyStockItem, on_delete=models.PROTECT, related_name="+", verbose_name="Номенклатура")
    qty = models.DecimalField("Количество", max_digits=14, decimal_places=3)
    price = models.DecimalField("Цена", max_digits=14, decimal_places=2, default=0)
    movement = models.DecimalField(
        "Движение", max_digits=14, decimal_places=3, null=True, blank=True,
        help_text="Знаковое изменение остатка склада-источника. Заполняется при проведении.",
    )
    amount = models.DecimalField("Сумма", max_digits=16, decimal_places=2, default=0)

    class Meta:
        ordering = ("pk",)
        constraints = [models.UniqueConstraint(fields=["document", "item"], name="prop_stock_line_item_uniq")]
        verbose_name = "Строка складского документа"
        verbose_name_plural = "Строки складского документа"

    def __str__(self):
        return f"{self.item_id} × {self.qty}"
