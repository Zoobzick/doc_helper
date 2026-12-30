from datetime import date
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.forms import formset_factory
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from orgs_app.models import Person
from .dispatch_forms import DispatchForm, MachineForm, SlingerForm
from .models import Slinger, TransportEvent, TransportRequest, TransportUserSettings
from .services import build_docx

CRANE = "cert checked ppr slinger slinger_cert slinger_date remember extra".split()
POWER = "power order order_date issuer voltage permit permit_date".split()
GENERAL = "organization contract date contact phone site place author approver guard safety".split()
PRESETS = [
    ["Экскаватор HITACHI 330", "Гидромолот", "Разбивка армопояса"],
    ["Погрузчик фронтальный", "", "Подвоз материалов, уборка и вывоз снега, обратная засыпка"],
    ["Поливомойка", "Щётка", "Уборка территории"],
    ["Длинномер", "", "Перевозка материалов"],
    ["Газель бортовая", "", "Перевозка контрольных образцов бетона"],
    ["Манипулятор", "", "Перевозка материалов"],
]


def snapshot(data):
    return {key: value.isoformat() if isinstance(value, date) else value
            for key, value in data.items() if key not in ("version", "remember")}


@transaction.atomic
def store(user, form, machines, pk):
    common = snapshot(form.cleaned_data)
    if pk:
        obj = get_object_or_404(TransportRequest.objects.select_for_update(), pk=pk, batch__isnull=False)
        if form.cleaned_data["version"] != obj.revision:
            form.add_error(None, "Заявка уже изменена. Откройте её заново.")
            return
        obj.revision += 1
        obj.pdfs.all().delete()
        batch = obj.batch
    else:
        batch = uuid4()
    for machine in machines:
        data = {**common, **snapshot(machine.cleaned_data)}
        if data["kind"] != "crane":
            for key in CRANE:
                data.pop(key, None)
        if not pk:
            obj = TransportRequest(created_by=user, batch=batch)
        obj.dispatch = data
        for key in ("organization", "phone", "site", "place", "author", "approver", "date"):
            setattr(obj, key, form.cleaned_data[key])
        obj.reviewer = data["contact"]
        obj.save()
        obj.items.update_or_create(defaults={
            "vehicle": data["vehicle"], "quantity": data["quantity"], "work": data["work"],
            "start": data["start"], "end": data["end"],
            "mode": "day" if data["start"] == data["end"] else "period",
            "shift": "24" if "круглосуточно" in data["hours"].lower() else "2" if data["hours"] == "С 20 до 8" else "1",
        })
        action = "Изменена" if pk else "Создана"
        TransportEvent.objects.create(request=obj, user=user, text=f"{action} заявка, версия {obj.revision}")
    if form.cleaned_data["remember"] and any(m.cleaned_data["kind"] == "crane" for m in machines):
        Slinger.objects.update_or_create(owner=user, name=common["slinger"], defaults={
            "certificate": common["slinger_cert"], "checked": form.cleaned_data["slinger_date"]})
    TransportUserSettings.objects.update_or_create(user=user, defaults={
        "dispatch_defaults": {key: common[key] for key in GENERAL if key != "date"}})
    return obj


def style(form):
    for field in form.visible_fields():
        widget = field.field.widget
        widget.attrs["class"] = {"checkbox": "form-check-input", "select": "form-select"}.get(
            getattr(widget, "input_type", ""), "form-control")


@login_required
def prepare(request, pk=None, copy=False):
    mode = "change" if pk and not copy else "add"
    user = request.user
    if not user.has_perm("transport_app." + mode + "_transportrequest"):
        raise PermissionDenied
    if copy and not user.has_perm("transport_app.view_transportrequest"):
        raise PermissionDenied
    source = get_object_or_404(TransportRequest, pk=pk, batch__isnull=False) if pk else None
    editing = source if not copy else None
    defaults = TransportUserSettings.objects.filter(user=user).first()
    initial = {}
    if source:
        initial.update(source.dispatch)
    elif defaults:
        initial.update(defaults.dispatch_defaults or defaults.values)
    initial["version"] = editing.revision if editing else 1
    if not editing:
        initial["date"] = timezone.localdate()
    slingers = list(Slinger.objects.filter(owner=user).values("name", "certificate", "checked"))
    if not source and len(slingers) == 1:
        row = slingers[0]
        initial.update(slinger=row["name"], slinger_cert=row["certificate"], slinger_date=row["checked"])
    data = request.POST if request.method == "POST" else None
    form = DispatchForm(data, initial=initial)
    limit = 1 if editing else 30
    Machines = formset_factory(MachineForm, min_num=1, validate_min=True, extra=0,
                               max_num=limit, validate_max=True, absolute_max=limit)
    machines = Machines(data, initial=[initial] if source else None, prefix="machines")
    for machine in machines:
        machine.empty_permitted = False
    if data is not None and form.is_valid() and machines.is_valid():
        obj = store(user, form, machines, editing.pk if editing else None)
        if obj:
            messages.success(request, f"Сохранено заявок — {len(machines)}.")
            return redirect("transport:detail", pk=obj.pk)
    style(form)
    for machine in machines:
        style(machine)
    people = Person.objects.filter(is_active=True) if user.has_perm("orgs_app.view_person") else []
    return render(request, "transport_app/prepare.html", {
        "form": form, "machines": machines, "editing": editing, "copy": copy,
        "general": [form[k] for k in GENERAL], "power": [form[k] for k in POWER],
        "crane": [form[k] for k in CRANE], "slingers": slingers, "people": people, "presets": PRESETS,
    })


@login_required
@permission_required("transport_app.view_transportrequest", raise_exception=True)
def document(request, pk, archive=False):
    obj = get_object_or_404(TransportRequest, pk=pk, batch__isnull=False)
    buffer = BytesIO()
    if archive:
        with ZipFile(buffer, "w", ZIP_DEFLATED) as output:
            for row in TransportRequest.objects.filter(batch=obj.batch):
                stream = BytesIO()
                build_docx(row, stream)
                output.writestr(f"Заявка {row.pk} — {row.date:%d.%m.%Y}.docx", stream.getvalue())
        filename = f"Заявки от {obj.date:%d.%m.%Y}.zip"
    else:
        build_docx(obj, buffer)
        filename = f"Заявка №{obj.pk} от {obj.date:%d.%m.%Y}.docx"
    buffer.seek(0)
    return FileResponse(buffer, as_attachment=True, filename=filename)


@login_required
@permission_required("transport_app.add_transportrequest", raise_exception=True)
def directory(request, pk=None):
    rows = Slinger.objects.filter(owner=request.user)
    entry = get_object_or_404(rows, pk=pk) if pk else None
    form = SlingerForm(request.POST if request.method == "POST" else None, instance=entry)
    if form.is_valid():
        if rows.exclude(pk=pk).filter(name=form.cleaned_data["name"]).exists():
            form.add_error("name", "Такой стропальщик уже есть в списке.")
        else:
            form.instance.owner = request.user
            form.save()
            return redirect("transport:slingers")
    style(form)
    return render(request, "transport_app/slingers.html", {"rows": rows, "form": form, "entry": entry})


@login_required
@permission_required("transport_app.add_transportrequest", raise_exception=True)
@require_POST
def forget(request, pk):
    get_object_or_404(Slinger, owner=request.user, pk=pk).delete()
    return redirect("transport:slingers")
