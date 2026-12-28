import json
from hashlib import sha256

from django.core.exceptions import PermissionDenied
from django.core.signing import BadSignature, Signer

from .models import Entry


def act_selection(request):
    """Validate the journal selection both before rendering and when saving."""
    if not request.user.has_perm("journals_app.view_entry"):
        raise PermissionDenied
    signer = Signer(salt=f"ojr-act-{request.user.pk}")
    preparing = "journal_ids" in request.POST
    try:
        if preparing:
            ids = json.loads(request.POST["journal_ids"])
        else:
            original = signer.unsign_object(request.POST["journal_source"])
            ids = original["ids"]
    except (ValueError, BadSignature) as exc:
        raise ValueError from exc
    if not isinstance(ids, list) or not ids or not all(type(pk) is int and 0 < pk < 2**63 for pk in ids):
        raise ValueError
    qs = Entry.objects.filter(pk__in=ids)
    if not preparing:
        qs = qs.select_for_update()
    rows = list(qs)
    if len(rows) != len(ids):
        raise ValueError
    names = list(dict.fromkeys(row.name for row in rows))
    snapshot = json.dumps([(row.day.isoformat(), row.name) for row in rows], ensure_ascii=False)
    selection = {"ids": [row.pk for row in rows], "digest": sha256(snapshot.encode()).hexdigest()}
    if not preparing and selection != original:
        raise ValueError
    token = signer.sign_object(selection, compress=True)
    return rows, {"journal_source": token, "journal_count": len(rows), "journal_names": names}
