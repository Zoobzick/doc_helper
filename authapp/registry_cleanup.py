"""Подтверждение очистки реестров в разделе администрирования."""
import hashlib

from django.contrib import messages
from django.core import signing
from django.db import transaction
from django.db.models.deletion import ProtectedError, RestrictedError
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache


def _ids(model, lock):
    rows = model.objects.order_by("pk")
    if lock:
        rows = rows.select_for_update()
    return list(rows.values_list("pk", flat=True))


@never_cache
def confirm_cleanup(request, model, title, list_url, *, revisions=None):
    """Связать подтверждение с пользователем и составом реестра на 10 минут."""
    submit = request.method == "POST"
    error = ""
    with transaction.atomic():
        ids = _ids(model, submit)
        revision_ids = _ids(revisions, submit) if revisions else []
        snapshot = {
            "user": str(request.user.pk),
            "model": model._meta.label,
            "records": hashlib.sha256(repr((ids, revision_ids)).encode()).hexdigest(),
        }
        salt = "registry-cleanup"
        if submit:
            try:
                previous = signing.loads(request.POST.get("snapshot", ""), salt=salt, max_age=600)
            except signing.BadSignature:
                previous = None
            if previous != snapshot:
                error = "Состав изменился или подтверждение устарело. Проверьте количество ещё раз."
            elif request.POST.get("confirmation", "").strip() != title:
                error = "Название не совпало. Ничего не удалено."
            elif ids:
                try:
                    with transaction.atomic():
                        model.objects.filter(pk__in=ids).delete()
                except (ProtectedError, RestrictedError):
                    error = "Есть защищённые связи с другими документами. Ничего не удалено."
                else:
                    messages.success(request, f"Реестр «{title}» очищен. Записей удалено — {len(ids)}.")
                    return redirect(list_url)

    return render(request, "components/registry_cleanup.html", {
        "title": title, "list_url": list_url, "count": len(ids),
        "has_revisions": revisions is not None, "revision_count": len(revision_ids),
        "snapshot": signing.dumps(snapshot, salt=salt), "error": error,
    })
