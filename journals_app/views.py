from datetime import timedelta
from uuid import uuid4

from django import forms
from django.contrib.auth.decorators import permission_required
from django.db import transaction
from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST

from .export import journal_xlsx
from .models import Entry


WATERPROOFING = {
    "first": "1-й слой гидроизоляции",
    "second": "2-й слой гидроизоляции",
    "third": "3-й слой гидроизоляции",
    "extra": "Дополнительный слой гидроизоляции",
    "protection": "Защита гидроизоляции",
}


class PeriodForm(forms.Form):
    name = forms.CharField(max_length=512)
    start = forms.DateField()
    end = forms.DateField()

    def clean(self):
        data = super().clean()
        if "start" in data and "end" in data and data["end"] < data["start"]:
            raise forms.ValidationError("Окончание работ раньше начала.")
        return data

    def entries(self):
        data = self.cleaned_data
        group = uuid4()
        for offset in range((data["end"] - data["start"]).days + 1):
            yield Entry(day=data["start"] + timedelta(days=offset), name=data["name"], group=group)


class EditForm(forms.Form):
    name = forms.CharField(max_length=512)
    day = forms.DateField(required=False)
    whole = forms.BooleanField(required=False)

    def clean(self):
        data = super().clean()
        if not data.get("whole") and not data.get("day"):
            raise forms.ValidationError("Укажите дату записи.")
        return data


def error(message):
    return JsonResponse({"error": message}, status=400)


@permission_required("journals_app.view_entry", raise_exception=True)
def journal(request):
    entries = list(Entry.objects.order_by("-day", "pk").values("id", "day", "name", "group"))
    return render(request, "journals_app/ojr.html", {"entries": entries, "layers": WATERPROOFING})


@require_GET
@permission_required("journals_app.view_entry", raise_exception=True)
def export_journal(request):
    order = "day" if request.GET.get("order") == "asc" else "-day"
    entries = Entry.objects.order_by(order, "pk").values_list("day", "name")
    return FileResponse(
        journal_xlsx(entries.iterator()), as_attachment=True, filename="ОЖР.xlsx",
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@require_POST
@permission_required(["journals_app.view_entry", "journals_app.add_entry"], raise_exception=True)
@transaction.atomic
def add(request):
    reinforce = request.POST.get("reinforce")
    if request.POST.get("waterproofing"):
        selected = request.POST.getlist("layer")
        if reinforce or not selected or not set(selected).issubset(WATERPROOFING):
            return error("Выберите виды работ по гидроизоляции.")
        periods = [PeriodForm(request.POST, prefix=key) for key in WATERPROOFING if key in selected]
    else:
        work = PeriodForm(request.POST)
        periods = [work]
        if reinforce:
            periods.insert(0, PeriodForm(request.POST, prefix="steel"))
    for period in periods:
        if not period.is_valid():
            message = next(iter(period.errors.values()))[0]
            if period.prefix in WATERPROOFING:
                message = f"{WATERPROOFING[period.prefix]} — {message}"
            return error(message)
    if reinforce:
        if not work.cleaned_data["name"].lower().startswith("бетонирование"):
            return error("Проверьте наименование бетонирования.")
        if periods[0].cleaned_data["end"] >= work.cleaned_data["start"]:
            return error("Армирование должно закончиться до начала бетонирования.")
    rows = []
    for period in periods:
        # Catch accidental year changes before allocating a large batch.
        if (period.cleaned_data["end"] - period.cleaned_data["start"]).days >= 366:
            return error("За один раз можно добавить до 366 дней каждого вида работ.")
        rows.extend(period.entries())
    Entry.objects.bulk_create(rows)
    return JsonResponse({"added": len(rows), "rows": [
        {"id": row.pk, "day": row.day, "group": row.group, "name": row.name} for row in rows
    ]})


@require_POST
@permission_required(["journals_app.view_entry", "journals_app.change_entry"], raise_exception=True)
@transaction.atomic
def edit(request, pk):
    form = EditForm(request.POST)
    if not form.is_valid():
        return error(next(iter(form.errors.values()))[0])
    row = get_object_or_404(Entry, pk=pk)
    data = form.cleaned_data
    if data["whole"]:
        count = Entry.objects.filter(group=row.group).update(name=data["name"])
    else:
        count = Entry.objects.filter(pk=pk).update(name=data["name"], day=data["day"])
    return JsonResponse({"updated": count})


@require_POST
@permission_required(["journals_app.view_entry", "journals_app.delete_entry"], raise_exception=True)
def delete(request, pk):
    get_object_or_404(Entry, pk=pk).delete()
    return JsonResponse({"deleted": pk})
