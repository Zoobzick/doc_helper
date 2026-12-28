import uuid

from django.db import models


class Entry(models.Model):
    day = models.DateField("Дата", db_index=True)
    name = models.CharField("Наименование работ", max_length=512)
    group = models.UUIDField(default=uuid.uuid4, db_index=True, editable=False)
    acts = models.ManyToManyField("acts_app.Act", related_name="journal_entries", blank=True)

    class Meta:
        ordering = ["day", "pk"]
        verbose_name = "запись ОЖР"
        verbose_name_plural = "записи ОЖР"
