from __future__ import annotations

from datetime import datetime
import io
import logging
import re
from pathlib import Path
import shutil
import subprocess
import zipfile
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.paginator import Paginator
from django.db import router, transaction
from django.db.models import Q, Max, Prefetch
from django.db.models.deletion import Collector, ProtectedError
from django.http import HttpRequest, HttpResponse, JsonResponse, FileResponse
from journals_app.selection import act_selection
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import DetailView, ListView

from django.utils.decorators import method_decorator
from django.views.decorators.clickjacking import xframe_options_sameorigin

from acts_app.forms import (
    SAMPLE_ACT_TITLE,
    ActAttachmentFormSet,
    ActAttachmentCreateFormSet,
    ActForm,
    ActNoteForm,
    AookForm,
    AookManualSourceActFormSet,
    AookProtocolFormSet,
    ActMaterialFormSet,
    ActProjectsForm,
)
from acts_app.models import (
    Act,
    Aook,
    AookManualSourceAct,
    AookSourceAct,
    ActStatus,
    AttachmentType,
    ActParty,
    ActApprovalItem, ActAttachment, ActMaterialItem,
)

from acts_app.services.registry_p3_docx_generator import generate_and_save_registry_p3_docx, get_registry_p3_docx_paths
from acts_app.services.bulk_export import build_acts_bulk_export_zip
from acts_app.services.aook_xlsx_generator import (
    generate_and_save_aook_files,
    get_aook_generated_paths,
    get_aook_registry_pdf_path,
)

from acts_app.services.act_docx_generator import generate_act_docx, DocxRenderError, get_act_docx_paths
from acts_app.services.appendix_builder import AppendixBuilder, AppendixBuilderError
from acts_app.services.date_format import fmt_date_range_g
from acts_app.services.material_resolver import resolve_material_fields
from acts_app.services.signatories import (
    inherit_authorization,
    resolve_act_parties,
    resolve_party,
    get_candidates_for_party,
    choose_authorization_for_party,
    reset_choices_for_act_on_date_change,
    validate_before_finalize,
    freeze_signatories_to_snapshots,
)
from directive_app.models import ActRole

try:
    from projects_app.models import Project
except Exception:  # pragma: no cover
    Project = None


# -------------------------
# helpers
# -------------------------

def _parse_int_list(values: list[str]) -> list[int]:
    out: list[int] = []
    for v in values:
        s = (v or "").strip()
        if s.isdigit():
            out.append(int(s))
    return out


def _parse_int_list_from_post(request: HttpRequest, name: str) -> list[int]:
    return _parse_int_list(request.POST.getlist(name))


def _fmt_date(d) -> str:
    return d.strftime("%d.%m.%Y") if d else "—"


def _parse_search_date(raw: str):
    s = (raw or "").strip()
    if not s:
        return None

    for fmt in ("%d.%m.%Y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _parse_iso_date(raw: str):
    s = (raw or "").strip()
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def _build_bulk_export_filename(date_from, date_to) -> str:
    if date_from and date_to:
        period = f"{date_from:%d.%m.%Y}-{date_to:%d.%m.%Y}"
    elif date_from:
        period = f"from-{date_from:%d.%m.%Y}"
    elif date_to:
        period = f"to-{date_to:%d.%m.%Y}"
    else:
        period = "all"
    return f"acts_export_{period}.zip"


def _unlink_file(path: Path) -> None:
    try:
        if path.exists() and path.is_file():
            path.unlink()
    except Exception:
        pass


def _delete_act_files(act: Act) -> None:
    paths: set[Path] = set()

    try:
        for path in get_act_docx_paths(act):
            paths.add(path)
            paths.add(path.with_suffix(".pdf"))
    except Exception:
        pass

    registries = list(act.attachments.filter(type=AttachmentType.MATERIALS_REGISTRY))
    for registry in registries:
        try:
            for path in get_registry_p3_docx_paths(act=act, registry=registry):
                paths.add(path)
                paths.add(path.with_suffix(".pdf"))
        except Exception:
            pass

    for attachment in act.attachments.all():
        file_field = getattr(attachment, "file", None)
        if file_field:
            try:
                file_field.delete(save=False)
            except Exception:
                pass

    for path in paths:
        _unlink_file(path)

    attachments_dir = Path(settings.MEDIA_ROOT) / "acts" / str(act.uuid)
    try:
        if attachments_dir.exists() and attachments_dir.is_dir():
            shutil.rmtree(attachments_dir)
    except Exception:
        pass


def _safe_remove_tree(path: Path, allowed_roots: list[Path]) -> None:
    try:
        resolved_path = path.resolve()
    except Exception:
        return

    is_allowed = False
    for root in allowed_roots:
        try:
            resolved_path.relative_to(root.resolve())
            is_allowed = True
            break
        except Exception:
            continue

    if not is_allowed:
        return

    try:
        if resolved_path.exists() and resolved_path.is_dir():
            shutil.rmtree(resolved_path)
    except Exception:
        pass


def _delete_aook_files(aook: Aook) -> None:
    allowed_roots = [Path(settings.ACTS_DIR), Path(settings.MEDIA_ROOT)]

    try:
        output_dir = get_aook_generated_paths(aook)["output_dir"]
        _safe_remove_tree(output_dir, allowed_roots)
    except Exception:
        pass

    legacy_dir = Path(settings.MEDIA_ROOT) / "aook" / str(aook.uuid)
    _safe_remove_tree(legacy_dir, allowed_roots)


def _ensure_act_can_be_deleted(act: Act) -> None:
    collector = Collector(using=router.db_for_write(Act))
    collector.collect([act])


def _detach_act_from_document_batches(act: Act) -> int:
    try:
        from documents_app.models import (
            DocumentBatchAct,
            DocumentBatchProject,
            DocumentBatchProjectReviewStatus,
            GeneratedDocument,
        )
    except Exception:
        return 0

    batch_items = list(
        DocumentBatchAct.objects
        .filter(act=act)
        .values("id", "batch_id", "project_id")
    )
    if not batch_items:
        return 0

    affected_batch_ids = {item["batch_id"] for item in batch_items}
    affected_pairs = {(item["batch_id"], item["project_id"]) for item in batch_items}

    DocumentBatchAct.objects.filter(id__in=[item["id"] for item in batch_items]).delete()

    for batch_id, project_id in affected_pairs:
        remaining_items = list(
            DocumentBatchAct.objects
            .filter(batch_id=batch_id, project_id=project_id)
            .order_by("order", "id")
        )
        changed_items = []
        for order, item in enumerate(remaining_items, start=1):
            if item.order != order:
                item.order = order
                changed_items.append(item)
        if changed_items:
            DocumentBatchAct.objects.bulk_update(changed_items, ["order"])

    GeneratedDocument.objects.filter(batch_id__in=affected_batch_ids).update(is_actual=False)

    for batch_id, project_id in affected_pairs:
        DocumentBatchProject.objects.filter(batch_id=batch_id, project_id=project_id).update(
            review_status=DocumentBatchProjectReviewStatus.PENDING,
            review_started_at=None,
            review_started_by=None,
            reviewed_at=None,
            reviewed_by=None,
        )

    return len(affected_batch_ids)


def _month_range_filter_q(d_from, d_to):
    """
    Фильтр по отчетному месяцу акта: act_year/act_month.
    Эти поля считаются от даты окончания работ.
    """
    y1, m1 = int(d_from.year), int(d_from.month)
    y2, m2 = int(d_to.year), int(d_to.month)

    if (y1, m1) > (y2, m2):
        y1, m1, y2, m2 = y2, m2, y1, m1

    left = Q(act_year__gt=y1) | (Q(act_year=y1) & Q(act_month__gte=m1))
    right = Q(act_year__lt=y2) | (Q(act_year=y2) & Q(act_month__lte=m2))

    return left & right


def _apply_month_period_filter(qs, d_from, d_to):
    if d_from and d_to:
        return qs.filter(_month_range_filter_q(d_from, d_to))
    if d_from:
        return qs.filter(
            Q(act_year__gt=d_from.year) |
            (Q(act_year=d_from.year) & Q(act_month__gte=d_from.month))
        )
    if d_to:
        return qs.filter(
            Q(act_year__lt=d_to.year) |
            (Q(act_year=d_to.year) & Q(act_month__lte=d_to.month))
        )
    return qs


def _organizations_qs():
    from orgs_app.models import Organization  # noqa: WPS433
    return Organization.objects.filter(is_active=True).order_by("short_name")


def _first_project_id_from_cleaned_projects(projects) -> int | None:
    try:
        first = projects.order_by("id").first()
        return first.id if first else None
    except Exception:
        return None


def _project_label(p) -> str:
    def _get_first_attr(obj, names: tuple[str, ...]) -> str:
        for n in names:
            if hasattr(obj, n):
                val = (getattr(obj, n) or "").strip()
                if val:
                    return val
        return ""

    code = _get_first_attr(p, ("full_code", "code", "cipher", "number"))
    name = _get_first_attr(p, ("name", "title", "short_name"))

    if code and name:
        return f"{code} — {name}"
    return code or name or str(p)


def _set_projects_queryset_for_form(projects_form: ActProjectsForm, selected_ids: list[int]) -> None:
    if Project is None:
        return
    projects_form.fields["projects"].queryset = Project.objects.filter(id__in=selected_ids).order_by("id")


def _selected_projects_for_render(selected_ids: list[int]) -> list[dict]:
    if Project is None or not selected_ids:
        return []
    qs = Project.objects.filter(id__in=selected_ids).order_by("id")
    return [{"id": p.id, "label": _project_label(p)} for p in qs]


def _approval_auto_label(a) -> str:
    parts = []
    if getattr(a, "project", None):
        parts.append(a.project.full_code)

    if hasattr(a, "get_status_display"):
        parts.append(a.get_status_display())

    if getattr(a, "created_at", None):
        parts.append(a.created_at.strftime("%d.%m.%Y"))

    desc = (getattr(a, "description", "") or "").strip()
    if desc:
        parts.append(desc)

    return " — ".join(parts)


def _approval_label_short(a) -> str:
    proj = getattr(a, "project", None)
    proj_code = (getattr(proj, "full_code", "") or "").strip() if proj else ""
    proj_part = proj_code or "Общее"

    status_part = ""
    if hasattr(a, "get_status_display"):
        status_part = (a.get_status_display() or "").strip()

    dt = getattr(a, "created_at", None)
    date_part = dt.strftime("%d.%m.%Y") if dt else "—"

    desc = (getattr(a, "description", "") or "").strip()
    if len(desc) > 60:
        desc = desc[:60].rstrip() + "…"

    parts = [proj_part]
    if status_part:
        parts.append(status_part)
    parts.append(date_part)
    if desc:
        parts.append(desc)

    return " — ".join(parts)


DEFAULT_PARTY_ROLES = [
    ActRole.TECH_CUSTOMER_CONTROL,
    ActRole.BUILDER_REP,
    ActRole.BUILDER_CONTROL,
    ActRole.DESIGN_REP,
    ActRole.CONTRACTOR_REP,
]

AOOK_SOURCE_KEYWORDS = ("армирование", "бетонирование", "металлоизоляция")


def _aook_candidate_acts_qs(project_id: int):
    keyword_q = Q()
    for keyword in AOOK_SOURCE_KEYWORDS:
        keyword_q |= Q(work_name__icontains=keyword)
    return (
        Act.objects.filter(projects__id=project_id)
        .filter(keyword_q)
        .distinct()
        .prefetch_related("projects")
        .order_by("work_start_date", "work_end_date", "act_date", "number", "id")
    )


def _aook_selected_acts(*, project_id: int, source_ids: list[int]) -> list[Act]:
    if not source_ids:
        return []
    ordering = {act_id: position for position, act_id in enumerate(source_ids)}
    acts = list(_aook_candidate_acts_qs(project_id).filter(id__in=source_ids))
    acts.sort(key=lambda act: ordering.get(act.id, len(ordering)))
    return acts


def _aook_period_from_acts(acts: list[Act]):
    starts = [act.work_start_date for act in acts if act.work_start_date]
    ends = [act.work_end_date for act in acts if act.work_end_date]
    return (min(starts) if starts else None, max(ends) if ends else None)


def _aook_period_from_manual_source_items(items: list[AookManualSourceAct]):
    dates = [item.document_date for item in items if item.document_date]
    return (min(dates) if dates else None, max(dates) if dates else None)


def _combine_aook_periods(*periods):
    starts = [start for start, _ in periods if start]
    ends = [end for _, end in periods if end]
    return (min(starts) if starts else None, max(ends) if ends else None)


def _parse_aook_source_ids(request: HttpRequest) -> list[int]:
    return _parse_int_list(request.POST.getlist("source_acts"))


@dataclass(frozen=True)
class AppendixSearchRow:
    source: str
    source_label: str
    document_title: str
    material_name: str
    document_no: str
    document_date: object
    document_date_label: str
    act: Act
    file_url: str
    object_url: str
    tracks_paper: bool = False
    paper_status: str = ""
    original_act: Act | None = None

    @property
    def primary_url(self) -> str:
        return self.file_url or self.object_url


def _get_last_act_for_user_or_global(*, user, exclude_act_id: int | None = None) -> Act | None:
    qs = Act.objects.all().order_by("-created_at", "-id")

    if exclude_act_id is not None:
        qs = qs.exclude(id=exclude_act_id)

    if hasattr(Act, "created_by_id"):
        qs = qs.filter(created_by=user)

    return qs.first()


@transaction.atomic
def ensure_default_parties_for_act(*, act: Act, user) -> None:
    if act.parties.exists():
        return

    prev = _get_last_act_for_user_or_global(user=user, exclude_act_id=act.id)

    prev_parties = []
    if prev:
        prev_parties = list(prev.parties.select_related("organization", "chosen_authorization").order_by("position", "id"))

    prev_by_role: dict[str, ActParty] = {}
    prev_other: list[ActParty] = []

    for p in prev_parties:
        if p.role == ActRole.OTHER_REP:
            prev_other.append(p)
        else:
            prev_by_role[p.role] = p

    pos = 1
    to_create: list[ActParty] = []

    for role in DEFAULT_PARTY_ROLES:
        prev_p = prev_by_role.get(role)
        to_create.append(
            ActParty(
                act=act,
                role=role,
                organization=getattr(prev_p, "organization", None),
                is_enabled=getattr(prev_p, "is_enabled", True),
                position=pos,
                chosen_authorization=None,
            )
        )
        pos += 1

    if prev_other:
        for op in prev_other:
            to_create.append(
                ActParty(
                    act=act,
                    role=ActRole.OTHER_REP,
                    organization=op.organization,
                    is_enabled=op.is_enabled,
                    position=pos,
                    chosen_authorization=None,
                )
            )
            pos += 1
    else:
        to_create.append(
            ActParty(
                act=act,
                role=ActRole.OTHER_REP,
                organization=None,
                is_enabled=True,
                position=pos,
                chosen_authorization=None,
            )
        )

    other_sources = iter(prev_other)
    for party in to_create:
        previous = next(other_sources, None) if party.role == ActRole.OTHER_REP else prev_by_role.get(party.role)
        inherit_authorization(party, previous, act.act_date)

    ActParty.objects.bulk_create(to_create)


def _act_parties_context(act: Act) -> dict:
    return {
        "act": act,
        "resolved_parties": resolve_act_parties(act),
        "organizations": list(_organizations_qs()),
        "preview_date": None,
    }


def _act_parties_context_for_date(act: Act, date_override) -> dict:
    parties = list(act.parties.select_related("organization", "chosen_authorization").order_by("position", "id"))
    resolved = [resolve_party(p, date_override) for p in parties]
    return {
        "act": act,
        "resolved_parties": resolved,
        "organizations": list(_organizations_qs()),
        "preview_date": date_override,
    }


def _approval_items_from_post(request: HttpRequest) -> list[dict]:
    from approvals_app.models import Approval  # noqa: WPS433

    ids = _parse_int_list_from_post(request, "approvals")
    approvals_map = {
        a.id: a
        for a in Approval.objects.filter(id__in=ids).only("id", "description")
    }

    items = []
    for aid in ids:
        approval = approvals_map.get(aid)
        fallback = (getattr(approval, "description", "") or "").strip()

        items.append(
            {
                "id": int(aid),
                "label": (request.POST.get(f"approval_label_{aid}", "") or "").strip(),
                "fallback": fallback,
                "sheets": int(request.POST.get(f"approval_sheets_{aid}", 1)),
            }
        )
    return items


def _save_approval_items(*, act: Act, request: HttpRequest) -> None:
    approval_ids = _parse_int_list_from_post(request, "approvals")

    ActApprovalItem.objects.filter(act=act).delete()

    pos = 1
    for approval_id in approval_ids:
        ActApprovalItem.objects.create(
            act=act,
            approval_id=approval_id,
            position=pos,
            sheets_count=int(request.POST.get(f"approval_sheets_{approval_id}", 1)),
            label_override=(request.POST.get(f"approval_label_{approval_id}", "") or "").strip(),
        )
        pos += 1

    if hasattr(act, "approvals"):
        act.approvals.clear()


def _first_existing_file_url(obj) -> str | None:
    """
    (obj) любой объект модели.
    Пытаемся найти файловое поле по частым именам, и вернуть .url если файл есть.
    """
    if obj is None:
        return None

    candidates = ("file", "pdf", "scan", "document", "doc", "attachment")
    for name in candidates:
        if hasattr(obj, name):
            f = getattr(obj, name, None)
            if not f:
                continue
            try:
                if getattr(f, "url", None) and getattr(f, "name", ""):
                    return f.url
            except Exception:
                continue
    return None


def _docx_to_pdf_cached(docx_path: Path) -> Path:
    """
    (docx_path) путь к docx.
    Возвращает путь к pdf рядом с docx.
    Если pdf нет или он старее docx — пересобирает через LibreOffice.
    """
    if not docx_path.exists():
        raise FileNotFoundError(f"DOCX not found: {docx_path}")

    out_dir = docx_path.parent
    pdf_path = out_dir / (docx_path.stem + ".pdf")

    if pdf_path.exists():
        try:
            if pdf_path.stat().st_mtime >= docx_path.stat().st_mtime:
                return pdf_path
        except Exception:
            pass

    cmd = [
        "libreoffice",
        "--headless",
        "--nologo",
        "--nofirststartwizard",
        "--convert-to",
        "pdf",
        "--outdir",
        str(out_dir),
        str(docx_path),
    ]
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError:
        raise RuntimeError("LibreOffice не найден. Установи пакет libreoffice на сервере.")
    except subprocess.CalledProcessError as e:
        err = ""
        try:
            err = (e.stderr or b"").decode("utf-8", errors="ignore")
        except Exception:
            err = str(e)
        raise RuntimeError(f"Не удалось конвертировать DOCX→PDF: {err[:500]}")

    if not pdf_path.exists():
        raise RuntimeError("Конвертация завершилась без ошибки, но PDF не появился.")

    return pdf_path


# -------------------------
# NEW: projects ajax search
# -------------------------

class ProjectsSearchView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = ("acts_app.add_act", "acts_app.change_act")

    def has_permission(self):
        user = self.request.user
        return user.has_perm("acts_app.add_act") or user.has_perm("acts_app.change_act")

    def get(self, request: HttpRequest) -> JsonResponse:
        if Project is None:
            return JsonResponse({"results": []})

        q = (request.GET.get("q") or "").strip()

        project_fields = {f.name for f in Project._meta.get_fields() if getattr(f, "concrete", False)}

        def project_label(p) -> str:
            code = ""
            for name in ("full_code", "code", "cipher", "number"):
                if name in project_fields:
                    code = (getattr(p, name, "") or "").strip()
                    if code:
                        break

            title = ""
            for name in ("name", "title", "short_name"):
                if name in project_fields:
                    title = (getattr(p, name, "") or "").strip()
                    if title:
                        break

            if code and title:
                return f"{code} — {title}"
            return code or title or str(p)

        if not q:
            act_fields = {f.name for f in Act._meta.get_fields() if getattr(f, "concrete", False)}
            if "updated_at" in act_fields:
                dt_field = "updated_at"
            elif "created_at" in act_fields:
                dt_field = "created_at"
            elif "act_date" in act_fields:
                dt_field = "act_date"
            else:
                dt_field = "id"

            qs = (
                     Project.objects.filter(acts__isnull=False)
                     .annotate(last_used=Max(f"acts__{dt_field}"))
                     .order_by("-last_used", "-id")
                     .distinct()
                 )[:6]

            return JsonResponse({"results": [{"id": p.id, "label": project_label(p)} for p in qs]})

        qs = Project.objects.all()
        cond = Q()
        for fname in ("full_code", "code", "cipher", "number", "name", "title", "short_name"):
            if fname in project_fields:
                cond |= Q(**{f"{fname}__icontains": q})

        if cond:
            qs = qs.filter(cond)

        qs = qs.order_by("id")[:30]
        return JsonResponse({"results": [{"id": p.id, "label": project_label(p)} for p in qs]})


class ApprovalsDatatableView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.add_act"

    def get(self, request: HttpRequest) -> JsonResponse:
        from approvals_app.models import Approval  # noqa: WPS433

        draw = int(request.GET.get("draw") or 1)
        start = int(request.GET.get("start") or 0)
        length = int(request.GET.get("length") or 10)
        length = min(max(length, 5), 50)

        search = (request.GET.get("search[value]") or "").strip()

        base_qs = Approval.objects.select_related("project").only(
            "id",
            "status",
            "created_at",
            "construction",
            "description",
            "file",
            "project__full_code",
        )

        records_total = base_qs.count()

        qs = base_qs
        if search:
            qs = qs.filter(
                Q(project__full_code__icontains=search)
                | Q(description__icontains=search)
                | Q(status__icontains=search)
            )

        records_filtered = qs.count()
        qs = qs.order_by("-created_at", "-id")[start:start + length]

        data = []
        for a in qs:
            proj = a.project.full_code if a.project_id and a.project else "Общее"
            status = a.get_status_display() if hasattr(a, "get_status_display") else (a.status or "")
            created = a.created_at.strftime("%d.%m.%Y") if a.created_at else "—"
            desc_full = (a.description or "").strip()
            desc_short = desc_full or "—"
            construction = (a.construction or "").strip() or "—"

            data.append(
                {
                    "id": a.id,
                    "project": proj,
                    "construction": construction,
                    "status": status,
                    "created_at": created,
                    "description": desc_short,
                    "description_full": desc_full,
                    "label": _approval_label_short(a),
                    "preview_url": reverse("acts_app:approval_open", kwargs={"pk": a.id}) if a.file else "",
                }
            )

        return JsonResponse(
            {"draw": draw, "recordsTotal": records_total, "recordsFiltered": records_filtered, "data": data}
        )


# -------------------------
# list/detail
# -------------------------

class ActListView(LoginRequiredMixin, PermissionRequiredMixin, ListView):
    permission_required = "acts_app.view_act"
    model = Act
    template_name = "acts_app/act_list.html"
    context_object_name = "acts"
    paginate_by = 20

    def get_paginate_by(self, queryset):
        # У АООК собственная пагинация через aook_page.
        return None if self.request.GET.get("tab", "").strip() == "aook" else self.paginate_by

    def _parse_any_date(self, raw: str):
        """
        raw (str) — значение из GET date_from/date_to
        Поддерживает:
        - YYYY-MM-DD (из input[type=date])
        - DD.MM.YYYY (если пользователь руками)
        """
        d = _parse_iso_date(raw)
        if d:
            return d
        return _parse_search_date(raw)

    def get_queryset(self):
        if self.request.GET.get("tab", "").strip() == "aook":
            return Act.objects.none()
        # 1) базовый queryset + сортировка по created_at (самые свежие)
        qs = (
            Act.objects
            .only("uuid", "number", "status", "work_name", "act_date", "created_at")
            .prefetch_related(Prefetch("projects", queryset=Project.objects.only("full_code")))
            .order_by("-created_at", "-id")
        )

        # 2) фильтр по проекту (ПЕРВЫМ, как ты просил)
        project_id = (self.request.GET.get("project") or "").strip()
        if project_id.isdigit():
            qs = qs.filter(projects__id=int(project_id)).distinct()

        # 3) фильтр по периоду (по act_year/act_month, НЕ по act_date)
        date_from_raw = (self.request.GET.get("date_from") or "").strip()
        date_to_raw = (self.request.GET.get("date_to") or "").strip()

        d_from = self._parse_any_date(date_from_raw) if date_from_raw else None
        d_to = self._parse_any_date(date_to_raw) if date_to_raw else None

        qs = _apply_month_period_filter(qs, d_from, d_to)

        # 4) переключатель: все акты или только черновики
        status = (self.request.GET.get("status") or "").strip()
        if status == ActStatus.DRAFT:
            qs = qs.filter(status=ActStatus.DRAFT)

        # 5) общий поиск по всем колонкам (ПОСЛЕДНИМ)
        q = (self.request.GET.get("q") or "").strip()
        if q:
            filters = Q()

            # № акта
            filters |= Q(number__icontains=q)

            # работы
            filters |= Q(work_name__icontains=q)

            # если ввели дату — ищем совпадение по act_date (полезно как “точный поиск”)
            parsed_date = _parse_search_date(q)
            if parsed_date:
                filters |= Q(act_date=parsed_date)

            # если ввели год (2026)
            if q.isdigit() and len(q) == 4:
                filters |= Q(act_year=int(q))

            # проекты (как у тебя уже делалось)
            if Project is not None:
                project_fields = {f.name for f in Project._meta.get_fields() if getattr(f, "concrete", False)}

                proj_q = Q()
                for fname in ("full_code", "code", "cipher", "number", "name", "title", "short_name"):
                    if fname in project_fields:
                        proj_q |= Q(**{f"projects__{fname}__icontains": q})

                if proj_q:
                    filters |= proj_q

            qs = qs.filter(filters).distinct()

        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        # чтобы select2 проекта сохранял выбранное значение
        project_id = (self.request.GET.get("project") or "").strip()
        selected = []
        if project_id.isdigit() and Project is not None:
            p = Project.objects.filter(id=int(project_id)).first()
            if p:
                selected = [{"id": p.id, "label": _project_label(p)}]

        ctx["selected_projects"] = selected
        ctx["active_tab"] = "aook" if (self.request.GET.get("tab") or "").strip() == "aook" else "aosr"
        if ctx["active_tab"] == "aosr":
            return ctx

        aook_qs = (
            Aook.objects.select_related("project")
            .only("uuid", "number", "act_date", "work_name", "project__full_code")
            .order_by("-act_date", "-id")
        )
        if project_id.isdigit():
            aook_qs = aook_qs.filter(project_id=int(project_id))

        date_from_raw = (self.request.GET.get("date_from") or "").strip()
        date_to_raw = (self.request.GET.get("date_to") or "").strip()
        d_from = self._parse_any_date(date_from_raw) if date_from_raw else None
        d_to = self._parse_any_date(date_to_raw) if date_to_raw else None
        if d_from and d_to and d_from > d_to:
            d_from, d_to = d_to, d_from
        if d_from:
            aook_qs = aook_qs.filter(act_date__gte=d_from)
        if d_to:
            aook_qs = aook_qs.filter(act_date__lte=d_to)

        q = (self.request.GET.get("q") or "").strip()
        if q:
            aook_filters = Q(number__icontains=q) | Q(work_name__icontains=q)
            parsed_date = _parse_search_date(q)
            if parsed_date:
                aook_filters |= Q(act_date=parsed_date)
            if Project is not None:
                project_fields = {f.name for f in Project._meta.get_fields() if getattr(f, "concrete", False)}
                project_q = Q()
                for fname in ("full_code", "code", "cipher", "number", "name", "title", "short_name"):
                    if fname in project_fields:
                        project_q |= Q(**{f"project__{fname}__icontains": q})
                if project_q:
                    aook_filters |= project_q
            aook_qs = aook_qs.filter(aook_filters).distinct()

        aook_paginator = Paginator(aook_qs, self.paginate_by)
        aook_page_obj = aook_paginator.get_page(self.request.GET.get("aook_page") or 1)
        ctx["aooks"] = aook_page_obj.object_list
        ctx["aook_page_obj"] = aook_page_obj
        ctx["aook_is_paginated"] = aook_page_obj.has_other_pages()
        return ctx


def _project_choices_for_aook():
    if Project is None:
        return []
    return Project.objects.all().order_by("full_code", "id")


def _save_aook_source_items(*, aook: Aook, source_ids: list[int]) -> None:
    AookSourceAct.objects.filter(aook=aook).delete()
    acts_map = {
        act.id: act
        for act in _aook_selected_acts(project_id=aook.project_id, source_ids=source_ids)
    }
    items = []
    for position, act_id in enumerate(source_ids, start=1):
        if act_id not in acts_map:
            continue
        items.append(AookSourceAct(aook=aook, act_id=act_id, position=position))
    if items:
        AookSourceAct.objects.bulk_create(items)


class AookCreateView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.add_act"
    template_name = "acts_app/aook_form.html"

    def get(self, request: HttpRequest) -> HttpResponse:
        project_id = request.GET.get("project")
        selected_project = None
        source_acts = []
        initial = {}

        if project_id and str(project_id).isdigit() and Project is not None:
            selected_project = Project.objects.filter(id=int(project_id)).first()
            source_acts = list(_aook_candidate_acts_qs(int(project_id)))
            start, end = _aook_period_from_acts(source_acts)
            initial = {"work_start_date": start, "work_end_date": end}

        return render(
            request,
            self.template_name,
            {
                "mode": "create",
                "project_choices": _project_choices_for_aook(),
                "selected_project": selected_project,
                "source_acts": source_acts,
                "form": AookForm(initial=initial),
                "manual_source_formset": AookManualSourceActFormSet(prefix="manual_sources"),
                "protocol_formset": AookProtocolFormSet(prefix="protocols"),
            },
        )

    @transaction.atomic
    def post(self, request: HttpRequest) -> HttpResponse:
        project_id = request.POST.get("project")
        selected_project = None
        source_ids = _parse_aook_source_ids(request)
        source_acts = []
        if project_id and str(project_id).isdigit() and Project is not None:
            selected_project = Project.objects.filter(id=int(project_id)).first()
            if selected_project:
                source_acts = _aook_selected_acts(project_id=selected_project.id, source_ids=source_ids)

        form = AookForm(request.POST)
        aook = Aook(project=selected_project, created_by=request.user) if selected_project else Aook(created_by=request.user)
        manual_source_formset = AookManualSourceActFormSet(request.POST, instance=aook, prefix="manual_sources")
        protocol_formset = AookProtocolFormSet(request.POST, instance=aook, prefix="protocols")
        manual_source_items: list[AookManualSourceAct] = []
        form_is_valid = form.is_valid()
        manual_source_formset_is_valid = manual_source_formset.is_valid()
        protocol_formset_is_valid = protocol_formset.is_valid()
        forms_are_valid = form_is_valid and manual_source_formset_is_valid and protocol_formset_is_valid
        if forms_are_valid:
            manual_source_items = manual_source_formset.save(commit=False)

        if not selected_project:
            messages.error(request, "Выбери проект для АООК.")
        elif not source_acts and not manual_source_items:
            messages.error(request, "Выбери хотя бы один исходный АОСР или добавь ручную строку реестра.")
        elif forms_are_valid:
            aook = form.save(commit=False)
            aook.project = selected_project
            aook.created_by = request.user
            start, end = _combine_aook_periods(
                _aook_period_from_acts(source_acts),
                _aook_period_from_manual_source_items(manual_source_items),
            )
            aook.work_start_date = start or aook.work_start_date
            aook.work_end_date = end or aook.work_end_date
            aook.aosr_registry_number = f"П-3.{aook.number}"
            aook.protocols_registry_number = f"П-6.{aook.number}"
            aook.save()

            _save_aook_source_items(aook=aook, source_ids=source_ids)
            manual_source_formset.instance = aook
            manual_source_formset.save()
            protocol_formset.instance = aook
            protocol_formset.save()

            try:
                generate_and_save_aook_files(aook)
            except Exception as exc:
                messages.warning(request, f"АООК сохранён, но файлы не сгенерированы: {exc}")
            else:
                messages.success(request, f"АООК №{aook.number} создан.")
            return redirect("acts_app:aook_detail", uuid=str(aook.uuid))

        if selected_project:
            source_acts = list(_aook_candidate_acts_qs(selected_project.id))

        return render(
            request,
            self.template_name,
            {
                "mode": "create",
                "project_choices": _project_choices_for_aook(),
                "selected_project": selected_project,
                "source_acts": source_acts,
                "selected_source_ids": set(source_ids),
                "form": form,
                "manual_source_formset": manual_source_formset,
                "protocol_formset": protocol_formset,
            },
        )


class AookUpdateView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"
    template_name = "acts_app/aook_form.html"

    def get_object(self, uuid: str) -> Aook:
        return get_object_or_404(Aook.objects.select_related("project"), uuid=uuid)

    def get(self, request: HttpRequest, uuid: str) -> HttpResponse:
        aook = self.get_object(uuid)
        source_acts = list(_aook_candidate_acts_qs(aook.project_id))
        selected_source_ids = set(aook.source_act_items.values_list("act_id", flat=True))
        return render(
            request,
            self.template_name,
            {
                "mode": "update",
                "aook": aook,
                "project_choices": _project_choices_for_aook(),
                "selected_project": aook.project,
                "source_acts": source_acts,
                "selected_source_ids": selected_source_ids,
                "form": AookForm(instance=aook),
                "manual_source_formset": AookManualSourceActFormSet(instance=aook, prefix="manual_sources"),
                "protocol_formset": AookProtocolFormSet(instance=aook, prefix="protocols"),
            },
        )

    @transaction.atomic
    def post(self, request: HttpRequest, uuid: str) -> HttpResponse:
        aook = self.get_object(uuid)
        source_ids = _parse_aook_source_ids(request)
        source_acts = _aook_selected_acts(project_id=aook.project_id, source_ids=source_ids)
        form = AookForm(request.POST, instance=aook)
        manual_source_formset = AookManualSourceActFormSet(request.POST, instance=aook, prefix="manual_sources")
        protocol_formset = AookProtocolFormSet(request.POST, instance=aook, prefix="protocols")
        manual_source_items: list[AookManualSourceAct] = []
        form_is_valid = form.is_valid()
        manual_source_formset_is_valid = manual_source_formset.is_valid()
        protocol_formset_is_valid = protocol_formset.is_valid()
        forms_are_valid = form_is_valid and manual_source_formset_is_valid and protocol_formset_is_valid
        if forms_are_valid:
            manual_source_items = manual_source_formset.save(commit=False)

        if not source_acts and not manual_source_items:
            messages.error(request, "Выбери хотя бы один исходный АОСР или добавь ручную строку реестра.")
        elif forms_are_valid:
            aook = form.save(commit=False)
            start, end = _combine_aook_periods(
                _aook_period_from_acts(source_acts),
                _aook_period_from_manual_source_items(manual_source_items),
            )
            aook.work_start_date = start or aook.work_start_date
            aook.work_end_date = end or aook.work_end_date
            aook.aosr_registry_number = f"П-3.{aook.number}"
            aook.protocols_registry_number = f"П-6.{aook.number}"
            aook.save()
            _save_aook_source_items(aook=aook, source_ids=source_ids)
            manual_source_formset.save()
            protocol_formset.save()

            try:
                generate_and_save_aook_files(aook)
            except Exception as exc:
                messages.warning(request, f"АООК сохранён, но файлы не сгенерированы: {exc}")
            else:
                messages.success(request, f"АООК №{aook.number} обновлён.")
            return redirect("acts_app:aook_detail", uuid=str(aook.uuid))

        source_acts = list(_aook_candidate_acts_qs(aook.project_id))
        return render(
            request,
            self.template_name,
            {
                "mode": "update",
                "aook": aook,
                "project_choices": _project_choices_for_aook(),
                "selected_project": aook.project,
                "source_acts": source_acts,
                "selected_source_ids": set(source_ids),
                "form": form,
                "manual_source_formset": manual_source_formset,
                "protocol_formset": protocol_formset,
            },
        )


class AookDetailView(LoginRequiredMixin, PermissionRequiredMixin, DetailView):
    permission_required = "acts_app.view_act"
    model = Aook
    template_name = "acts_app/aook_detail.html"
    context_object_name = "aook"
    slug_field = "uuid"
    slug_url_kwarg = "uuid"

    def get_queryset(self):
        return (
            Aook.objects.select_related("project")
            .prefetch_related("source_act_items__act", "manual_source_act_items", "protocol_items")
        )


class AookRebuildFilesView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"

    def post(self, request: HttpRequest, uuid: str) -> HttpResponse:
        aook = get_object_or_404(Aook, uuid=uuid)
        try:
            generate_and_save_aook_files(aook)
        except Exception:
            logging.getLogger(__name__).exception("Сбой при сборке АООК")
            messages.error(request, "Не удалось пересобрать файлы АООК. Проверьте состав и повторите сборку.")
        else:
            messages.success(request, "Файлы АООК пересобраны.")
        return redirect("acts_app:aook_detail", uuid=str(aook.uuid))


@method_decorator(xframe_options_sameorigin, name="dispatch")
class AookPdfPreviewView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.view_act"

    def get(self, request: HttpRequest, uuid: str) -> HttpResponse:
        aook = get_object_or_404(Aook, uuid=uuid)
        pdf_path = get_aook_generated_paths(aook)["main_pdf"]
        if not pdf_path.exists():
            generate_and_save_aook_files(aook)
            pdf_path = get_aook_generated_paths(aook)["main_pdf"]
        resp = FileResponse(pdf_path.open("rb"), content_type="application/pdf")
        resp["Content-Disposition"] = f'inline; filename="{pdf_path.name}"'
        return resp


@method_decorator(xframe_options_sameorigin, name="dispatch")
class AookRegistryPdfPreviewView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.view_act"
    registry_type = ""

    def get(self, request: HttpRequest, uuid: str) -> HttpResponse:
        aook = get_object_or_404(Aook, uuid=uuid)
        registry_pdf_path = get_aook_registry_pdf_path(aook, self.registry_type)
        if not registry_pdf_path.exists():
            generate_and_save_aook_files(aook)
        registry_pdf_path = get_aook_registry_pdf_path(aook, self.registry_type)
        resp = FileResponse(registry_pdf_path.open("rb"), content_type="application/pdf")
        resp["Content-Disposition"] = f'inline; filename="{registry_pdf_path.name}"'
        return resp


class AookZipDownloadView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.view_act"

    def get(self, request: HttpRequest, uuid: str) -> HttpResponse:
        aook = get_object_or_404(Aook.objects.prefetch_related("source_act_items__act"), uuid=uuid)
        main_pdf_path = get_aook_generated_paths(aook)["main_pdf"]
        registry_pdf_paths = [get_aook_registry_pdf_path(aook, registry_type) for registry_type in ("acts", "protocols")]
        if not main_pdf_path.exists() or any(not path.exists() for path in registry_pdf_paths):
            generate_and_save_aook_files(aook)
            main_pdf_path = get_aook_generated_paths(aook)["main_pdf"]
            registry_pdf_paths = [get_aook_registry_pdf_path(aook, registry_type) for registry_type in ("acts", "protocols")]

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
            if main_pdf_path.exists():
                archive.write(main_pdf_path, f"АООК/{main_pdf_path.name}")
                docx_path = main_pdf_path.with_suffix(".docx")
                if docx_path.exists():
                    archive.write(docx_path, f"АООК/{docx_path.name}")
            for registry_pdf_path in registry_pdf_paths:
                if registry_pdf_path.exists():
                    archive.write(registry_pdf_path, f"АООК/{registry_pdf_path.name}")

            acts = [item.act for item in aook.source_act_items.all()]
            acts_zip = build_acts_bulk_export_zip(acts)
            with zipfile.ZipFile(io.BytesIO(acts_zip.content), mode="r") as source_archive:
                for name in source_archive.namelist():
                    archive.writestr(f"Исходные АОСР/{name}", source_archive.read(name))

        buffer.seek(0)
        filename = f"aook_{aook.number}_{aook.act_date:%Y-%m-%d}.zip"
        return HttpResponse(
            buffer.getvalue(),
            content_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )


class AookDeleteView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.delete_act"

    @transaction.atomic
    def post(self, request: HttpRequest, uuid: str) -> HttpResponse:
        aook = get_object_or_404(Aook, uuid=uuid)
        aook_number = aook.number

        _delete_aook_files(aook)
        aook.delete()
        messages.success(request, f"АООК №{aook_number} удалён.")

        next_url = (request.POST.get("next") or "").strip()
        if next_url and url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(next_url)
        return redirect(f"{reverse('acts_app:act_list')}?tab=aook")


class ActDeleteView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.delete_act"

    @transaction.atomic
    def post(self, request: HttpRequest, uuid: str) -> HttpResponse:
        act = get_object_or_404(Act, uuid=uuid)
        act_number = act.number
        affected_batches_count = _detach_act_from_document_batches(act)

        try:
            _ensure_act_can_be_deleted(act)
        except ProtectedError:
            transaction.set_rollback(True)
            messages.error(
                request,
                "Акт нельзя удалить, потому что он уже используется в других разделах, например в комплекте сдачи ИД.",
            )
            return redirect("acts_app:act_list")

        _delete_act_files(act)
        act.delete()

        message = f"Акт №{act_number} удалён."
        if affected_batches_count:
            message += f" Убран из комплектов: {affected_batches_count}. Документы комплектов помечены неактуальными."
        messages.success(request, message)

        next_url = (request.POST.get("next") or "").strip()
        if next_url and url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(next_url)
        return redirect("acts_app:act_list")


class ActDuplicateView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = ("acts_app.view_act", "acts_app.add_act")

    @transaction.atomic
    def post(self, request: HttpRequest, uuid: str) -> HttpResponse:
        source = get_object_or_404(
            Act.objects.prefetch_related(
                "projects",
                "materials__passport",
                "attachments",
                "approval_items__approval",
                "parties__organization",
            ),
            uuid=uuid,
        )

        duplicate = Act.objects.create(
            created_by=request.user,
            number=source.number,
            act_date=source.act_date,
            work_name=source.work_name,
            work_start_date=source.work_start_date,
            work_end_date=source.work_end_date,
            work_norms_text=source.work_norms_text,
            allow_next_works_text=source.allow_next_works_text,
            extra_info_text=source.extra_info_text,
            copies_count=source.copies_count,
            status=ActStatus.DRAFT,
        )
        duplicate.projects.set(source.projects.all())

        material_items = [
            ActMaterialItem(
                act=duplicate,
                position=item.position,
                passport=item.passport,
                manual_name=item.manual_name,
                manual_doc_name=item.manual_doc_name,
                manual_doc_no=item.manual_doc_no,
                manual_doc_date=item.manual_doc_date,
                manual_doc_date_text=item.manual_doc_date_text,
                paper_status="copy" if item.tracks_paper else "",
                concrete_volume_m3=item.concrete_volume_m3,
                sheets_count=item.sheets_count,
            )
            for item in source.materials.all()
        ]
        if material_items:
            ActMaterialItem.objects.bulk_create(material_items)

        excluded_attachment_types = [
            AttachmentType.MATERIALS_REGISTRY,
            AttachmentType.DOCS_REGISTRY,
            AttachmentType.APPROVALS_REGISTRY,
        ]
        attachment_items = [
            ActAttachment(
                act=duplicate,
                type=item.type,
                title=item.title,
                doc_no=item.doc_no,
                doc_date=item.doc_date,
                doc_date_to=item.doc_date_to if SAMPLE_ACT_TITLE.match((item.title or "").strip()) else None,
                sheets_count=item.sheets_count,
                original_state=item.original_state,
            )
            for item in source.attachments.all()
            if item.type not in excluded_attachment_types
        ]
        if attachment_items:
            ActAttachment.objects.bulk_create(attachment_items)

        approval_items = [
            ActApprovalItem(
                act=duplicate,
                approval=item.approval,
                position=item.position,
                label_override=item.label_override,
                sheets_count=item.sheets_count,
            )
            for item in source.approval_items.all()
        ]
        if approval_items:
            ActApprovalItem.objects.bulk_create(approval_items)

        party_items = [
            ActParty(
                act=duplicate,
                role=item.role,
                organization=item.organization,
                is_enabled=item.is_enabled,
                position=item.position,
                chosen_authorization=None,
            )
            for item in source.parties.all()
        ]
        for party, previous in zip(party_items, source.parties.select_related("chosen_authorization").all()):
            inherit_authorization(party, previous, duplicate.act_date)
        if party_items:
            ActParty.objects.bulk_create(party_items)

        messages.success(
            request,
            "\u0410\u043a\u0442 \u2116{} \u0441\u0434\u0443\u0431\u043b\u0438\u0440\u043e\u0432\u0430\u043d. "
            "\u041f\u0440\u043e\u0432\u0435\u0440\u044c \u0436\u0451\u043b\u0442\u044b\u0435 \u043f\u043e\u043b\u044f \u0438 "
            "\u0441\u043e\u0445\u0440\u0430\u043d\u0438 \u043d\u043e\u0432\u044b\u0439 \u0430\u043a\u0442.".format(source.number),
        )
        url = reverse("acts_app:act_update", kwargs={"uuid": str(duplicate.uuid)})
        return redirect(f"{url}?duplicated=1")


class ActDetailView(LoginRequiredMixin, PermissionRequiredMixin, DetailView):
    permission_required = "acts_app.view_act"
    model = Act
    template_name = "acts_app/act_detail.html"
    context_object_name = "act"
    slug_field = "uuid"
    slug_url_kwarg = "uuid"

    REGISTRY_THRESHOLD = 5  # как в AppendixBuilder

    def get_queryset(self):
        return (
            Act.objects
            .prefetch_related(
                "projects",
                "materials",
                "materials__passport",
                "materials__passport__material",
                "appendix_lines",
                "attachments",
                "parties",
                "signatory_snapshots",
                "approval_items",
                "approval_items__approval",
            )
        )

    # -------------------------
    # helpers (UI only)
    # -------------------------

    def _is_grouped_material_line(self, label: str, grouped_material_labels: set[str]) -> bool:
        """
        Скрываем только строку, которую AppendixBuilder фактически
        сформировал из материалов. По знакам препинания тип строки
        определять нельзя: сгруппированные протоколы тоже содержат
        '№', 'от' и запятые.
        """
        return (label or "").strip() in grouped_material_labels

    def _looks_like_virtual_approval_line(self, label: str) -> bool:
        """
        AppendixBuilder при <5 approvals делает VIRTUAL-строки без source_attachment.
        """
        s = (label or "").strip().lower()
        if not s:
            return False
        return ("№" not in s) and (" от " not in s)

    def _build_material_rows_flat(self, materials: list) -> list[dict]:
        """
        Для UI: один паспорт = одна строка.

        Один паспорт, выбранный для нескольких материалов, выводится
        один раз. Разные паспорта остаются разными строками, даже если
        наименование материала совпадает.
        """
        grouped: dict[tuple, dict] = {}

        def norm(value: str) -> str:
            return " ".join((value or "").split()).casefold()

        for mi in materials:
            data = resolve_material_fields(mi)

            if mi.passport_id:
                key = ("passport", mi.passport_id)
            else:
                key = (
                    "manual",
                    norm(data["document_name"]),
                    norm(data["document_no"]),
                    norm(data["document_date_str"]),
                )

            material_name = (data["material_name"] or "").strip()
            if key in grouped:
                row = grouped[key]
                if material_name and material_name not in row["material_names"]:
                    row["material_names"].append(material_name)
                row["sheets"] = max(row["sheets"], int(mi.sheets_count or 0))
                continue

            parts = [data["document_name"]]
            if data["document_no"]:
                parts.append(f"№{data['document_no']}")
            if data["document_date_str"] and data["document_date_str"] != "—":
                parts.append(f"от {data['document_date_str']}")

            base = " ".join(parts).strip()
            url = None
            if mi.passport_id and getattr(mi, "passport", None) is not None:
                url = reverse("acts_app:passport_open", kwargs={"pk": mi.passport_id})

            grouped[key] = {
                "base": base,
                "material_names": [material_name] if material_name else [],
                "sheets": int(mi.sheets_count or 0),
                "url": url,
            }

        out: list[dict] = []
        for row in grouped.values():
            materials_text = ", ".join(row["material_names"])
            label = f"{row['base']}, {materials_text}".strip().strip(",")
            out.append(
                {"label": label or "—", "sheets": row["sheets"], "url": row["url"], "children": []}
            )
        return out

    def _build_approval_rows_flat(self, approval_items: list) -> list[dict]:
        """
        Для UI: каждое согласование отдельной строкой, с url на approval_open.
        """
        out: list[dict] = []
        for it in approval_items:
            approval = getattr(it, "approval", None)

            label = (it.label_override or "").strip()
            if not label and approval is not None:
                label = (getattr(approval, "description", "") or "").strip()

            url = reverse("acts_app:approval_open", kwargs={"pk": approval.id}) if approval is not None else None
            out.append(
                {"label": label or "—", "sheets": int(it.sheets_count or 0), "url": url, "children": []}
            )
        return out

    # -------------------------
    # main
    # -------------------------

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        act: Act = ctx["act"]

        materials = list(act.materials.all().order_by("position", "id"))
        approval_items = list(act.approval_items.all().order_by("position", "id"))
        attachments = list(act.attachments.all())
        appendix_lines = list(act.appendix_lines.all())
        snapshots = list(act.signatory_snapshots.all())

        materials_count = len(materials)
        approvals_count = len(approval_items)

        # флаги наличия строк-реестров в витрине приложений
        has_materials_registry_line = any(
            getattr(getattr(l, "source_attachment", None), "type", None) == AttachmentType.MATERIALS_REGISTRY
            for l in appendix_lines
        )
        approvals_reg_type = getattr(AttachmentType, "APPROVALS_REGISTRY", None)
        has_approvals_registry_line = any(
            approvals_reg_type
            and getattr(getattr(l, "source_attachment", None), "type", None) == approvals_reg_type
            for l in appendix_lines
        )

        grouped_material_labels: set[str] = set()
        if (not has_materials_registry_line) and (0 < materials_count < self.REGISTRY_THRESHOLD):
            grouped_material_labels = {
                (planned.label or "").strip()
                for planned in AppendixBuilder(act)._build_grouped_material_lines(act)
            }

        # кнопка "Реестр" (П-3)
        ctx["has_p3_registry"] = any(a.type == AttachmentType.MATERIALS_REGISTRY for a in attachments)

        appendix_rows: list[dict] = []

        # будем вставлять материалы “на место”, а approvals — всегда в конец
        insert_materials_at = None

        for line in appendix_lines:
            label = (line.label or "").strip()
            sheets = int(line.sheets_count or 0)

            src = getattr(line, "source_attachment", None)
            src_type = getattr(src, "type", None) if src is not None else None

            # --- Реестр материалов: разворачиваем ---
            if src_type == AttachmentType.MATERIALS_REGISTRY:
                children = []
                for mi in materials:
                    data = resolve_material_fields(mi)

                    parts = [data["document_name"]]
                    if data["document_no"]:
                        parts.append(f"№{data['document_no']}")
                    if data["document_date_str"] and data["document_date_str"] != "—":
                        parts.append(f"от {data['document_date_str']}")

                    base = " ".join(parts).strip()
                    mat = (data["material_name"] or "").strip()
                    child_label = f"{base}, {mat}".strip().strip(",")

                    url = None
                    if mi.passport_id and getattr(mi, "passport", None) is not None:
                        url = reverse("acts_app:passport_open", kwargs={"pk": mi.passport_id})

                    children.append(
                        {"label": child_label or "—", "sheets": int(mi.sheets_count or 0), "url": url}
                    )

                appendix_rows.append({"label": label or "—", "sheets": sheets, "children": children})
                continue

            # --- Реестр документов ---
            if hasattr(AttachmentType, "DOCS_REGISTRY") and src_type == AttachmentType.DOCS_REGISTRY:
                exclude_types = {
                    AttachmentType.EXEC_SCHEME,
                    AttachmentType.MATERIALS_REGISTRY,
                    AttachmentType.DOCS_REGISTRY,
                }
                if approvals_reg_type:
                    exclude_types.add(approvals_reg_type)

                children = []
                for a in sorted(attachments, key=lambda x: (x.created_at or 0)):
                    if a.type in exclude_types:
                        continue

                    title = (a.title or "").strip() or "—"
                    doc_no = (a.doc_no or "").strip()

                    parts = [title]
                    if doc_no:
                        parts.append(f"№{doc_no}")

                    date_str = fmt_date_range_g(a.doc_date, getattr(a, "doc_date_to", None))
                    if date_str:
                        parts.append(f"от {date_str}")

                    url = reverse("acts_app:act_attachment_open", kwargs={"pk": a.id}) if getattr(a, "file",
                                                                                                  None) else None
                    children.append(
                        {"label": " ".join(parts), "sheets": int(a.sheets_count or 0), "url": url}
                    )

                appendix_rows.append({"label": label or "—", "sheets": sheets, "children": children})
                continue

            # --- Реестр согласований: разворачиваем ---
            if approvals_reg_type and src_type == approvals_reg_type:
                children = []
                for it in approval_items:
                    approval = getattr(it, "approval", None)

                    label2 = (it.label_override or "").strip()
                    if not label2 and approval is not None:
                        label2 = (getattr(approval, "description", "") or "").strip()

                    url = reverse("acts_app:approval_open",
                                  kwargs={"pk": approval.id}) if approval is not None else None
                    children.append(
                        {"label": label2 or "—", "sheets": int(it.sheets_count or 0), "url": url}
                    )

                appendix_rows.append({"label": label or "—", "sheets": sheets, "children": children})
                continue

            # --- НЕТ реестра материалов и материалов < 5: скрываем склейку материалов ---
            if (not has_materials_registry_line) and (0 < materials_count < self.REGISTRY_THRESHOLD) and (src is None):
                if self._is_grouped_material_line(label, grouped_material_labels):
                    if insert_materials_at is None:
                        insert_materials_at = len(appendix_rows)
                    continue

            # --- НЕТ реестра согласований и approvals < 5: скрываем VIRTUAL строки approvals ---
            if (not has_approvals_registry_line) and approvals_reg_type and (
                    0 < approvals_count < self.REGISTRY_THRESHOLD) and (src is None):
                if self._looks_like_virtual_approval_line(label):
                    continue

            appendix_rows.append({"label": label or "—", "sheets": sheets, "children": []})

        # 1) вставляем плоские материалы “на место”
        if (not has_materials_registry_line) and (0 < materials_count < self.REGISTRY_THRESHOLD):
            flat_m = self._build_material_rows_flat(materials)
            if insert_materials_at is None:
                insert_materials_at = len(appendix_rows)
            appendix_rows[insert_materials_at:insert_materials_at] = flat_m

        # 2) вставляем плоские согласования ВСЕГДА В КОНЕЦ
        if approvals_reg_type and (not has_approvals_registry_line) and (0 < approvals_count < self.REGISTRY_THRESHOLD):
            flat_a = self._build_approval_rows_flat(approval_items)
            appendix_rows.extend(flat_a)

        ctx["appendix_rows"] = [{"pos": i + 1, **r} for i, r in enumerate(appendix_rows)]

        # ---- Signatories ----
        if act.status == ActStatus.FINAL and snapshots:
            ctx["signatories_source"] = "snapshot"
            ctx["signatories"] = sorted(snapshots, key=lambda x: (x.position or 0, x.id))
        else:
            ctx["signatories_source"] = "resolved"
            ctx["resolved_parties"] = resolve_act_parties(act)

        ctx["pdf_preview_url"] = reverse("acts_app:act_pdf_preview", kwargs={"uuid": str(act.uuid)})
        ctx["registry_pdf_preview_url"] = reverse(
            "acts_app:act_registry_p3_pdf_preview",
            kwargs={"uuid": str(act.uuid)},
        )
        ctx["note_form"] = ActNoteForm(instance=act)
        return ctx


class ActNoteUpdateView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"

    def post(self, request: HttpRequest, uuid: str) -> HttpResponse:
        act = get_object_or_404(Act, uuid=uuid)
        form = ActNoteForm(request.POST, instance=act)
        if form.is_valid():
            form.save()
            messages.success(request, "Примечание к акту сохранено.")
        else:
            messages.error(request, "Не удалось сохранить примечание.")
        return redirect("acts_app:act_detail", uuid=str(act.uuid))


class ProtocolListView(LoginRequiredMixin, PermissionRequiredMixin, ListView):
    permission_required = "acts_app.view_act"
    model = ActAttachment
    template_name = "acts_app/protocol_list.html"
    context_object_name = "rows"
    paginate_by = 50

    SORT_MAP = {
        "doc_no": "doc_no",
        "doc_date": "doc_date",
        "act_no": "act__number",
    }

    def get_queryset(self):
        qs = (
            ActAttachment.objects
            .exclude(original_state=ActAttachment.OriginalState.IGNORE)  # всё кроме "Не отслеживать"
            .select_related("act")
            .prefetch_related("act__projects")
        )

        # --- фильтр по шифру проекта (project_id) ---
        project_id = (self.request.GET.get("project") or "").strip()
        if project_id.isdigit():
            qs = qs.filter(act__projects__id=int(project_id)).distinct()

        # --- поиск ---
        q = (self.request.GET.get("q") or "").strip()
        if q:
            cond = (
                    Q(doc_no__icontains=q) |
                    Q(title__icontains=q) |
                    Q(act__number__icontains=q)
            )

            # поиск по шифрам проектов (full_code/code/cipher/number — что есть)
            if Project is not None:
                project_fields = {f.name for f in Project._meta.get_fields() if getattr(f, "concrete", False)}
                proj_q = Q()
                for fname in ("full_code", "code", "cipher", "number", "name", "title", "short_name"):
                    if fname in project_fields:
                        proj_q |= Q(**{f"act__projects__{fname}__icontains": q})
                if proj_q:
                    cond |= proj_q

            # если ввели дату — ищем по doc_date
            parsed = _parse_search_date(q) or _parse_iso_date(q)
            if parsed:
                cond |= Q(doc_date=parsed)

            qs = qs.filter(cond).distinct()

        # --- сортировка ---
        sort = (self.request.GET.get("sort") or "doc_no").strip()
        direction = (self.request.GET.get("dir") or "asc").strip()

        order_field = self.SORT_MAP.get(sort, "doc_no")
        if direction == "desc":
            order_field = "-" + order_field

        # стабильность
        return qs.order_by(order_field, "id")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)

        # список проектов для фильтра (если Project подключен)
        ctx["projects_for_filter"] = []
        if Project is not None:
            ctx["projects_for_filter"] = list(Project.objects.order_by("full_code").only("id", "full_code"))

        ctx["q"] = (self.request.GET.get("q") or "").strip()
        ctx["project_selected"] = (self.request.GET.get("project") or "").strip()
        ctx["sort"] = (self.request.GET.get("sort") or "doc_no").strip()
        ctx["dir"] = (self.request.GET.get("dir") or "asc").strip()
        return ctx


def _attachment_type_label(value: str) -> str:
    try:
        return AttachmentType(value).label
    except Exception:
        return value or "Документ акта"


def _appendix_search_project_filter(qs, project_id: str, relation_prefix: str):
    if project_id.isdigit():
        return qs.filter(**{f"{relation_prefix}projects__id": int(project_id)}).distinct()
    return qs


class AppendixSearchView(LoginRequiredMixin, PermissionRequiredMixin, ListView):
    permission_required = "acts_app.view_act"
    template_name = "acts_app/appendix_search.html"
    context_object_name = "rows"
    paginate_by = 50

    SOURCE_ALL = ""
    SOURCE_MATERIALS = "materials"
    SOURCE_ATTACHMENTS = "attachments"
    SOURCE_PROTOCOLS = "protocols"

    def get_queryset(self):
        q = (self.request.GET.get("q") or "").strip()
        project_id = (self.request.GET.get("project") or "").strip()
        source = (self.request.GET.get("source") or "").strip()

        if not q and not project_id and source == self.SOURCE_ALL:
            return []

        rows: list[AppendixSearchRow] = []

        if source in {self.SOURCE_ALL, self.SOURCE_MATERIALS}:
            material_qs = (
                ActMaterialItem.objects
                .select_related("act", "passport", "passport__material")
                .prefetch_related("act__projects")
                .order_by("-act__act_date", "-act__id", "position", "id")
            )
            material_qs = _appendix_search_project_filter(material_qs, project_id, "act__")

            if q:
                cond = (
                    Q(manual_name__icontains=q)
                    | Q(manual_doc_name__icontains=q)
                    | Q(manual_doc_no__icontains=q)
                    | Q(manual_doc_date_text__icontains=q)
                    | Q(passport__document_name__icontains=q)
                    | Q(passport__document_number__icontains=q)
                    | Q(passport__original_name__icontains=q)
                    | Q(passport__material__name__icontains=q)
                    | Q(act__number__icontains=q)
                    | Q(act__work_name__icontains=q)
                )
                if Project is not None:
                    project_fields = {f.name for f in Project._meta.get_fields() if getattr(f, "concrete", False)}
                    for fname in ("full_code", "code", "cipher", "number", "name", "title", "short_name"):
                        if fname in project_fields:
                            cond |= Q(**{f"act__projects__{fname}__icontains": q})
                parsed = _parse_search_date(q) or _parse_iso_date(q)
                if parsed:
                    cond |= Q(manual_doc_date=parsed) | Q(passport__document_date=parsed)
                material_qs = material_qs.filter(cond).distinct()

            materials = list(material_qs[:500])
            keys = {item.paper_key for item in materials if item.tracks_paper}
            originals = {
                item.original_key: item.act
                for item in ActMaterialItem.objects.filter(original_key__in=keys).select_related("act")
            }
            for item in materials:
                passport = item.passport if item.passport_id else None
                material_name = (
                    (getattr(getattr(passport, "material", None), "name", "") or "").strip()
                    or (item.manual_name or "").strip()
                )
                document_title = (
                    (getattr(passport, "document_name", "") or "").strip()
                    or (item.manual_doc_name or "").strip()
                    or "Материал"
                )
                document_no = (
                    (getattr(passport, "document_number", "") or "").strip()
                    or (item.manual_doc_no or "").strip()
                )
                document_date = getattr(passport, "document_date", None) or item.manual_doc_date
                document_date_label = ""
                if document_date:
                    try:
                        document_date_label = document_date.strftime("%d.%m.%Y")
                    except Exception:
                        document_date_label = str(document_date)
                elif item.manual_doc_date_text:
                    document_date_label = item.manual_doc_date_text
                object_url = (
                    reverse("acts_app:passport_open", kwargs={"pk": passport.pk})
                    if passport and getattr(passport, "file", None)
                    else ""
                )
                rows.append(
                    AppendixSearchRow(
                        source="materials",
                        tracks_paper=item.tracks_paper,
                        paper_status=item.paper_status,
                        original_act=originals.get(item.paper_key),
                        source_label="Материал",
                        document_title=document_title,
                        material_name=material_name,
                        document_no=document_no,
                        document_date=document_date,
                        document_date_label=(item.manual_doc_date_text if item.tracks_paper else "") or document_date_label,
                        act=item.act,
                        file_url="",
                        object_url=object_url,
                    )
                )

        if source in {self.SOURCE_ALL, self.SOURCE_ATTACHMENTS, self.SOURCE_PROTOCOLS}:
            attachment_qs = (
                ActAttachment.objects
                .select_related("act")
                .prefetch_related("act__projects")
                .order_by("-act__act_date", "-act__id", "created_at", "id")
            )
            attachment_qs = _appendix_search_project_filter(attachment_qs, project_id, "act__")

            if source == self.SOURCE_PROTOCOLS:
                attachment_qs = attachment_qs.filter(type=AttachmentType.TEST_PROTOCOL)

            if q:
                cond = (
                    Q(title__icontains=q)
                    | Q(doc_no__icontains=q)
                    | Q(file__icontains=q)
                    | Q(act__number__icontains=q)
                    | Q(act__work_name__icontains=q)
                )
                if Project is not None:
                    project_fields = {f.name for f in Project._meta.get_fields() if getattr(f, "concrete", False)}
                    for fname in ("full_code", "code", "cipher", "number", "name", "title", "short_name"):
                        if fname in project_fields:
                            cond |= Q(**{f"act__projects__{fname}__icontains": q})
                parsed = _parse_search_date(q) or _parse_iso_date(q)
                if parsed:
                    cond |= Q(doc_date=parsed) | Q(doc_date_to=parsed)
                attachment_qs = attachment_qs.filter(cond).distinct()

            for item in attachment_qs[:500]:
                file_url = (
                    reverse("acts_app:act_attachment_open", kwargs={"pk": item.pk})
                    if getattr(item, "file", None)
                    else ""
                )
                rows.append(
                    AppendixSearchRow(
                        source="attachments",
                        source_label=_attachment_type_label(item.type),
                        document_title=(item.title or "").strip() or _attachment_type_label(item.type),
                        material_name="",
                        document_no=(item.doc_no or "").strip(),
                        document_date=item.doc_date,
                        document_date_label=item.doc_date.strftime("%d.%m.%Y") if item.doc_date else "",
                        act=item.act,
                        file_url=file_url,
                        object_url="",
                    )
                )

        return sorted(
            rows,
            key=lambda row: (
                row.act.act_date or datetime.min.date(),
                row.act.id or 0,
                row.source_label,
                row.document_title,
            ),
            reverse=True,
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["q"] = (self.request.GET.get("q") or "").strip()
        ctx["project_selected"] = (self.request.GET.get("project") or "").strip()
        ctx["source_selected"] = (self.request.GET.get("source") or "").strip()
        ctx["has_filters"] = bool(ctx["q"] or ctx["project_selected"] or ctx["source_selected"])
        ctx["source_options"] = [
            (self.SOURCE_ALL, "Все приложения"),
            (self.SOURCE_MATERIALS, "Материалы"),
            (self.SOURCE_ATTACHMENTS, "Документы акта"),
            (self.SOURCE_PROTOCOLS, "Протоколы"),
        ]
        ctx["projects_for_filter"] = []
        if Project is not None:
            ctx["projects_for_filter"] = list(Project.objects.order_by("full_code").only("id", "full_code"))
        return ctx


# -------------------------
# passports ajax
# -------------------------

class PassportsDatatableView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.add_act"

    def get(self, request: HttpRequest) -> JsonResponse:
        from passports_app.models import Passport  # noqa: WPS433

        draw = int(request.GET.get("draw") or 1)
        start = int(request.GET.get("start") or 0)
        length = int(request.GET.get("length") or 10)
        length = min(max(length, 5), 50)

        search = (request.GET.get("search[value]") or "").strip()

        base_qs = Passport.objects.select_related("material").only(
            "id",
            "document_name",
            "document_number",
            "document_date",
            "document_date_text",
            "sheets_count",
            "material__name",
        )

        records_total = base_qs.count()

        qs = base_qs
        if search:
            qs = qs.filter(
                Q(material__name__icontains=search)
                | Q(document_name__icontains=search)
                | Q(document_number__icontains=search)
            )

        records_filtered = qs.count()
        qs = qs.order_by("-document_date", "-id")[start:start + length]

        data = []
        for p in qs:
            material = p.material.name if p.material_id and p.material else "—"
            doc_name = (p.document_name or "").strip() or "—"
            doc_no = (p.document_number or "").strip() or "—"
            doc_date = p.document_date_display or "—"
            label = f"{material} — {doc_name} №{doc_no} от {doc_date}"

            data.append(
                {
                    "id": p.id,
                    "material": material,
                    "doc_name": doc_name,
                    "doc_no": doc_no,
                    "doc_date": doc_date,
                    "doc_date_iso": p.document_date.isoformat() if p.document_date else "",
                    "doc_date_text": p.document_date_text,
                    "sheets_count": int(p.sheets_count or 1),
                    "label": label,
                    "preview_url": reverse("acts_app:passport_open", kwargs={"pk": p.id}),
                }
            )

        return JsonResponse(
            {"draw": draw, "recordsTotal": records_total, "recordsFiltered": records_filtered, "data": data}
        )


# -------------------------
# create/update
# -------------------------

def _act_error_summary(projects_form, act_form, material_fs, attach_fs):
    errors = []

    def collect(section, form, fallback):
        for name, messages in form.errors.items():
            label = form[name].label if name in form.fields else None
            location = f"{section} — {label}" if label else section
            target = form[name].auto_id if name in form.fields else fallback
            errors.extend((location, message, target) for message in messages)

    collect("Проекты", projects_form, "project-search")
    collect("Акт", act_form, "id_work_end_date")
    for section, formset, field in (
        ("Материалы", material_fs, "manual_name"),
        ("Документы", attach_fs, "doc_date"),
    ):
        fallback = f"id_{formset.prefix}-0-{field}"
        errors.extend((section, message, fallback) for message in formset.non_form_errors())
        for index, row in enumerate(formset.forms, 1):
            if not row.cleaned_data.get("DELETE"):
                collect(f"{section}, строка {index}", row, row[field].auto_id)
    return errors


class ActCreateView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.add_act"
    template_name = "acts_app/act_form.html"

    def get(self, request: HttpRequest) -> HttpResponse:
        return self.new_form(request, {}, {})

    def new_form(self, request, initial, source, *, materials=None):
        projects_form = ActProjectsForm()
        _set_projects_queryset_for_form(projects_form, selected_ids=[])

        act_form = ActForm(initial=initial)

        material_fs = ActMaterialFormSet(prefix="mat", initial=materials or [])
        if materials:
            material_fs.extra = len(materials)
        attach_fs = ActAttachmentCreateFormSet(prefix="att", act_number="")

        return render(
            request,
            self.template_name,
            {
                "projects_form": projects_form,
                "form": act_form,
                "material_formset": material_fs,
                "registry_count": len(materials or []),
                "attachment_formset": attach_fs,
                "mode": "create",
                **source,
                "selected_projects": [],
                "approval_items": [],
            },
        )

    def from_registry(self, request):
        from passports_app.models import Passport

        if not request.user.has_perm("passports_app.view_passport"):
            return self.handle_no_permission()
        raw = request.POST.getlist("registry_passport")
        ids = list(dict.fromkeys(int(v) for v in raw if v.isascii() and v.isdigit() and len(v) <= 18))
        if not ids or len(ids) != len(raw) or len(ids) > 250:
            messages.error(request, "Выберите от 1 до 250 разных паспортов для нового акта.")
            return redirect("passports:passports_list")
        records = Passport.objects.select_related("material").in_bulk(ids)
        if len(records) != len(ids):
            messages.error(request, "Состав паспортов изменился. Проверьте выбор в реестре.")
            return redirect("passports:passports_list")
        materials = []
        for pk in ids:
            item = records[pk]
            materials.append({
                "passport": pk, "manual_name": item.material.name if item.material else "",
                "manual_doc_name": item.document_name, "manual_doc_no": item.document_number,
                "manual_doc_date": item.document_date, "manual_doc_date_text": item.document_date_text,
                "sheets_count": item.sheets_count,
            })
        return self.new_form(request, {}, {}, materials=materials)

    @transaction.atomic
    def post(self, request: HttpRequest) -> HttpResponse:
        if "registry_passport" in request.POST:
            return self.from_registry(request)
        source = {}
        if "journal_ids" in request.POST or "journal_source" in request.POST:
            try:
                rows, source = act_selection(request)
            except ValueError:
                messages.error(request, "Записи ОЖР изменились или недоступны. Выберите их заново.")
                return redirect("journals:ojr")
            if "journal_ids" in request.POST:
                return self.new_form(request, {
                    "work_name": rows[0].name if len(source["journal_names"]) == 1 else "",
                    "work_start_date": rows[0].day,
                    "work_end_date": rows[-1].day,
                }, source)
        posted_ids = _parse_int_list(request.POST.getlist("projects"))

        projects_form = ActProjectsForm(request.POST)
        _set_projects_queryset_for_form(projects_form, selected_ids=posted_ids)

        act_form = ActForm(request.POST)

        project_id_hint = None
        if projects_form.is_valid():
            project_id_hint = _first_project_id_from_cleaned_projects(projects_form.cleaned_data["projects"])

        material_fs = ActMaterialFormSet(
            request.POST,
            prefix="mat",
            form_kwargs={"project_id": project_id_hint},
        )

        act_number_hint = (request.POST.get("number") or "").strip()
        attach_fs = ActAttachmentCreateFormSet(
            request.POST,
            request.FILES,
            prefix="att",
            act_number=act_number_hint,
        )

        if not (projects_form.is_valid() and act_form.is_valid() and material_fs.is_valid() and attach_fs.is_valid()):
            return render(
                request,
                self.template_name,
                {
                    "projects_form": projects_form,
                    "form": act_form,
                    "material_formset": material_fs,
                    "attachment_formset": attach_fs,
                    "mode": "create",
                    "act_errors": _act_error_summary(projects_form, act_form, material_fs, attach_fs),
                    **source,
                    "selected_projects": _selected_projects_for_render(posted_ids),
                    "approval_items": _approval_items_from_post(request),
                },
            )

        act = act_form.save()
        if source:
            act.journal_entries.set(rows)

        if hasattr(act, "created_by_id") and not getattr(act, "created_by_id", None):
            act.created_by = request.user
            act.save(update_fields=["created_by"])

        act.projects.set(projects_form.cleaned_data["projects"])

        _save_approval_items(act=act, request=request)

        ensure_default_parties_for_act(act=act, user=request.user)

        material_fs.instance = act
        attach_fs.instance = act
        material_fs.save()
        attach_fs.save()

        try:
            AppendixBuilder(act).rebuild()
            generate_act_docx(act)
            reg = act.attachments.filter(type=AttachmentType.MATERIALS_REGISTRY).order_by("-created_at", "-id").first()
            if reg:
                generate_and_save_registry_p3_docx(act=act, registry=reg)
            messages.success(request, "Акт сохранён. Приложения пересобраны. DOCX обновлён.")
        except AppendixBuilderError as e:
            messages.warning(request, f"Акт сохранён, но приложения не пересобраны: {e}")
        except DocxRenderError as e:
            messages.warning(request, f"Акт сохранён, но DOCX не собран: {e}")

        url = reverse("acts_app:act_detail", kwargs={"uuid": str(act.uuid)})
        recovery_token = request.POST.get("recovery_token", "")
        if re.fullmatch(r"[a-zA-Z0-9-]{1,80}", recovery_token):
            url += "?saved_form=" + recovery_token
        return redirect(url)


class ActUpdateView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"
    template_name = "acts_app/act_form.html"

    def get_object(self, uuid: str) -> Act:
        return get_object_or_404(Act, uuid=uuid)

    def get(self, request: HttpRequest, uuid: str) -> HttpResponse:
        act = self.get_object(uuid)
        ensure_default_parties_for_act(act=act, user=request.user)

        selected_ids = list(act.projects.values_list("id", flat=True))

        projects_form = ActProjectsForm(initial={"projects": act.projects.all()})
        _set_projects_queryset_for_form(projects_form, selected_ids=selected_ids)

        act_form = ActForm(instance=act)

        first_project = act.projects.order_by("id").first()
        project_id_hint = first_project.id if first_project else None

        material_fs = ActMaterialFormSet(
            instance=act,
            prefix="mat",
            form_kwargs={"project_id": project_id_hint},
        )

        attach_fs = ActAttachmentFormSet(instance=act, prefix="att", act_number=act.number)

        approval_items = [
            {
                "id": item.approval_id,
                "label": (
                        (item.label_override or "").strip()
                        or (getattr(item.approval, "description", "") or "").strip()
                ),
                "fallback": (getattr(item.approval, "description", "") or "").strip(),
                "sheets": int(item.sheets_count or 1),
            }
            for item in act.approval_items.select_related("approval", "approval__project").order_by("position", "id")
        ]

        return render(
            request,
            self.template_name,
            {
                "act": act,
                "projects_form": projects_form,
                "form": act_form,
                "material_formset": material_fs,
                "attachment_formset": attach_fs,
                "mode": "update",
                "duplicate_highlight": request.GET.get("duplicated") == "1",
                "selected_projects": _selected_projects_for_render(selected_ids),
                "approval_items": approval_items,
                **_act_parties_context(act),
            },
        )

    @transaction.atomic
    def post(self, request: HttpRequest, uuid: str) -> HttpResponse:
        act = self.get_object(uuid)
        ensure_default_parties_for_act(act=act, user=request.user)

        old_date = act.act_date

        posted_ids = _parse_int_list(request.POST.getlist("projects"))

        projects_form = ActProjectsForm(request.POST)
        _set_projects_queryset_for_form(projects_form, selected_ids=posted_ids)

        act_form = ActForm(request.POST, instance=act)

        project_id_hint = None
        if projects_form.is_valid():
            project_id_hint = _first_project_id_from_cleaned_projects(projects_form.cleaned_data["projects"])

        material_fs = ActMaterialFormSet(
            request.POST,
            instance=act,
            prefix="mat",
            form_kwargs={"project_id": project_id_hint},
        )

        act_number_hint = (request.POST.get("number") or act.number or "").strip()
        attach_fs = ActAttachmentFormSet(
            request.POST,
            request.FILES,
            instance=act,
            prefix="att",
            act_number=act_number_hint,
        )

        if not (projects_form.is_valid() and act_form.is_valid() and material_fs.is_valid() and attach_fs.is_valid()):
            return render(
                request,
                self.template_name,
                {
                    "act": act,
                    "projects_form": projects_form,
                    "form": act_form,
                    "material_formset": material_fs,
                    "attachment_formset": attach_fs,
                    "mode": "update",
                    "act_errors": _act_error_summary(projects_form, act_form, material_fs, attach_fs),
                    "duplicate_highlight": request.GET.get("duplicated") == "1",
                    "selected_projects": _selected_projects_for_render(posted_ids),
                    "approval_items": _approval_items_from_post(request),
                    **_act_parties_context(act),
                },
            )

        act = act_form.save()
        act.projects.set(projects_form.cleaned_data["projects"])

        _save_approval_items(act=act, request=request)

        if act.act_date != old_date:
            reset_choices_for_act_on_date_change(act)

        material_fs.save()
        attach_fs.save()

        try:
            AppendixBuilder(act).rebuild()
            generate_act_docx(act)
            reg = act.attachments.filter(type=AttachmentType.MATERIALS_REGISTRY).order_by("-created_at", "-id").first()
            if reg:
                generate_and_save_registry_p3_docx(act=act, registry=reg)
            messages.success(request, "Изменения сохранены. Приложения пересобраны. DOCX обновлён.")
        except AppendixBuilderError as e:
            messages.warning(request, f"Изменения сохранены, но приложения не пересобраны: {e}")
        except DocxRenderError as e:
            messages.warning(request, f"Изменения сохранены, но DOCX не собран: {e}")

        url = reverse("acts_app:act_detail", kwargs={"uuid": str(act.uuid)})
        return redirect(url)


# -------------------------
# Parties (HTMX/AJAX endpoints)
# -------------------------
# ... (всё дальше без изменений, я оставил как у тебя)
# -------------------------

class ActPartiesTableView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"

    def get(self, request: HttpRequest, uuid: str) -> HttpResponse:
        act = get_object_or_404(Act, uuid=uuid)
        ensure_default_parties_for_act(act=act, user=request.user)

        return render(
            request,
            "acts_app/partials/act_parties_table.html",
            _act_parties_context(act),
        )


class ActPartiesPreviewByDateView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"

    def get(self, request: HttpRequest, uuid: str) -> HttpResponse:
        act = get_object_or_404(Act, uuid=uuid)
        ensure_default_parties_for_act(act=act, user=request.user)

        date_param = request.GET.get("date")
        date_override = _parse_iso_date(date_param)

        if not date_override:
            return render(
                request,
                "acts_app/partials/act_parties_table.html",
                _act_parties_context(act),
            )

        return render(
            request,
            "acts_app/partials/act_parties_table.html",
            _act_parties_context_for_date(act, date_override),
        )


class ActPartyRowView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"

    def get(self, request: HttpRequest, party_uuid: str) -> HttpResponse:
        party = get_object_or_404(ActParty, uuid=party_uuid)
        resolved = resolve_party(party, party.act.act_date)

        return render(
            request,
            "acts_app/partials/act_party_row.html",
            {
                "party": party,
                "resolved": resolved,
                "organizations": list(_organizations_qs()),
            },
        )


class ActPartyToggleEnabledView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"

    @transaction.atomic
    def post(self, request: HttpRequest, party_uuid: str) -> HttpResponse:
        party = get_object_or_404(ActParty, uuid=party_uuid)

        key = f"is_enabled_{party_uuid}"
        raw = (request.POST.get(key) or "").strip().lower()
        is_enabled = raw in {"1", "true", "yes", "on"}

        party.is_enabled = is_enabled
        if not is_enabled:
            party.chosen_authorization = None
            party.authorization_inherited = False
        party.save(update_fields=["is_enabled", "chosen_authorization", "authorization_inherited"])

        resolved = resolve_party(party, party.act.act_date)
        return render(
            request,
            "acts_app/partials/act_party_row.html",
            {"party": party, "resolved": resolved, "organizations": list(_organizations_qs())},
        )


class ActPartySetOrganizationView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"

    @transaction.atomic
    def post(self, request: HttpRequest, party_uuid: str) -> HttpResponse:
        party = get_object_or_404(ActParty, uuid=party_uuid)

        key = f"organization_id_{party_uuid}"
        org_id_raw = (request.POST.get(key) or "").strip()
        org_id = int(org_id_raw) if org_id_raw.isdigit() else None

        if org_id is None:
            party.organization = None
        else:
            from orgs_app.models import Organization  # noqa: WPS433
            party.organization = get_object_or_404(Organization, id=org_id)

        party.chosen_authorization = None
        party.authorization_inherited = False
        party.save(update_fields=["organization", "chosen_authorization", "authorization_inherited"])

        resolved = resolve_party(party, party.act.act_date)
        return render(
            request,
            "acts_app/partials/act_party_row.html",
            {"party": party, "resolved": resolved, "organizations": list(_organizations_qs())},
        )


class ActPartyCandidatesView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"

    def get(self, request: HttpRequest, party_uuid: str) -> HttpResponse:
        party = get_object_or_404(ActParty, uuid=party_uuid)
        candidates = get_candidates_for_party(party, party.act.act_date)

        return render(
            request,
            "acts_app/partials/act_party_candidates.html",
            {"party": party, "candidates": candidates},
        )


class ActPartyChooseAuthorizationView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"

    @transaction.atomic
    def post(self, request: HttpRequest, party_uuid: str) -> HttpResponse:
        party = get_object_or_404(ActParty, uuid=party_uuid)

        auth_id_raw = (request.POST.get("authorization_id") or "").strip()
        if not auth_id_raw.isdigit():
            messages.error(request, "Не выбрано полномочие.")
            resolved = resolve_party(party, party.act.act_date)
            return render(
                request,
                "acts_app/partials/act_party_row.html",
                {"party": party, "resolved": resolved, "organizations": list(_organizations_qs())},
            )

        selection_error = ""
        try:
            choose_authorization_for_party(party=party, authorization_id=int(auth_id_raw))
        except ValidationError as exc:
            selection_error = " ".join(exc.messages)
        except Exception:
            logging.getLogger(__name__).exception("Ошибка выбора полномочия")
            selection_error = "Не удалось подтвердить выбор. Проверьте полномочия подписанта."

        party.refresh_from_db()
        resolved = resolve_party(party, party.act.act_date)
        return render(
            request,
            "acts_app/partials/act_party_row.html",
            {"party": party, "resolved": resolved, "selection_error": selection_error, "organizations": list(_organizations_qs())},
        )


class ActPartyAddOtherView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"

    @transaction.atomic
    def post(self, request: HttpRequest, uuid: str) -> HttpResponse:
        act = get_object_or_404(Act, uuid=uuid)
        ensure_default_parties_for_act(act=act, user=request.user)

        max_pos = act.parties.aggregate(m=Max("position")).get("m") or 0
        party = ActParty.objects.create(
            act=act,
            role=ActRole.OTHER_REP,
            organization=None,
            is_enabled=True,
            position=int(max_pos) + 1,
        )

        resolved = resolve_party(party, act.act_date)
        return render(
            request,
            "acts_app/partials/act_party_row.html",
            {"party": party, "resolved": resolved, "organizations": list(_organizations_qs())},
        )


class ActPartyDeleteOtherView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"

    @transaction.atomic
    def post(self, request: HttpRequest, party_uuid: str) -> HttpResponse:
        party = get_object_or_404(ActParty, uuid=party_uuid)

        if party.role != ActRole.OTHER_REP:
            messages.error(request, "Удалять можно только строки 'Иные лица'.")
            return HttpResponse(status=400)

        party.delete()
        return HttpResponse("")


# -------------------------
# Finalize
# -------------------------

class ActFinalizeView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"

    @transaction.atomic
    def post(self, request: HttpRequest, uuid: str) -> HttpResponse:
        act = get_object_or_404(Act, uuid=uuid)
        ensure_default_parties_for_act(act=act, user=request.user)

        try:
            validate_before_finalize(act)
        except Exception as e:
            messages.error(request, "Нельзя финализировать акт. Исправь блок подписантов.")
            try:
                from django.core.exceptions import ValidationError as DjangoValidationError
                if isinstance(e, DjangoValidationError):
                    for msg in e.messages:
                        messages.error(request, msg)
                else:
                    messages.error(request, str(e))
            except Exception:
                messages.error(request, str(e))
            return redirect("acts_app:act_update", uuid=str(act.uuid))

        freeze_signatories_to_snapshots(act)
        act.status = ActStatus.FINAL
        act.save(update_fields=["status"])

        messages.success(request, "Акт переведён в финальный. Подписанты зафиксированы.")
        return redirect("acts_app:act_detail", uuid=str(act.uuid))


# -------------------------
# rebuild appendix
# -------------------------

class ActRebuildAppendixView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"

    @transaction.atomic
    def post(self, request: HttpRequest, uuid: str) -> HttpResponse:
        act = get_object_or_404(Act, uuid=uuid)
        try:
            AppendixBuilder(act).rebuild()
            messages.success(request, "Приложения пересобраны.")
        except AppendixBuilderError as e:
            messages.error(request, f"Не удалось пересобрать приложения: {e}")
        return redirect("acts_app:act_detail", uuid=str(act.uuid))


# -------------------------
# passports labels
# -------------------------

class PassportsLabelsView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.change_act"

    def get(self, request: HttpRequest) -> JsonResponse:
        ids_raw = (request.GET.get("ids") or "").strip()
        if not ids_raw:
            return JsonResponse({"labels": {}})

        try:
            ids = [int(x) for x in ids_raw.split(",") if x.strip().isdigit()]
        except Exception:
            ids = []

        if not ids:
            return JsonResponse({"labels": {}})

        from passports_app.models import Passport  # noqa: WPS433

        qs = (
            Passport.objects
            .select_related("material")
            .filter(id__in=ids)
            .only("id", "document_name", "document_number", "document_date", "material__name")
        )

        labels = {}
        for p in qs:
            material = p.material.name if p.material_id and p.material else "—"
            doc_name = (p.document_name or "").strip() or "—"
            doc_no = (p.document_number or "").strip() or "—"
            doc_date = p.document_date_display or "—"
            labels[str(p.id)] = f"{material} — {doc_name} №{doc_no} от {doc_date}"

        return JsonResponse({"labels": labels})


class ActBulkExportView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.view_act"
    template_name = "acts_app/act_bulk_export.html"

    def _base_queryset(self, request: HttpRequest):
        date_from = _parse_iso_date(request.GET.get("date_from", ""))
        date_to = _parse_iso_date(request.GET.get("date_to", ""))
        if date_from is not None and date_to is not None and date_from > date_to:
            date_from, date_to = date_to, date_from

        creator_id = (request.GET.get("created_by") or "").strip()
        project_id = (request.GET.get("project") or "").strip()
        q = (request.GET.get("q") or "").strip()

        qs = Act.objects.prefetch_related("projects", "attachments").order_by("act_year", "act_month", "number", "id")
        qs = _apply_month_period_filter(qs, date_from, date_to)
        if creator_id.isdigit():
            qs = qs.filter(created_by_id=int(creator_id))
        if project_id.isdigit():
            qs = qs.filter(projects__id=int(project_id))
        if q:
            qs = qs.filter(Q(number__icontains=q) | Q(work_name__icontains=q))

        return qs.distinct(), date_from, date_to, creator_id, project_id, q

    def get(self, request: HttpRequest) -> HttpResponse:
        qs, date_from, date_to, creator_id, project_id, q = self._base_queryset(request)

        if request.GET.get("download") == "1":
            if not qs.exists():
                messages.error(request, "За выбранный период и фильтры акты не найдены. Архив не сформирован.")
                query = request.GET.copy()
                query.pop("download", None)
                url = reverse("acts_app:act_bulk_export")
                if query:
                    url = f"{url}?{query.urlencode()}"
                return redirect(url)

            result = build_acts_bulk_export_zip(qs)
            response = HttpResponse(result.content, content_type="application/zip")
            response["Content-Disposition"] = f'attachment; filename="{_build_bulk_export_filename(date_from, date_to)}"'
            download_token = (request.GET.get("download_token") or "").strip()
            if download_token:
                response.set_cookie("bulk_export_download_done", download_token, max_age=60, path="/", samesite="Lax")
            return response

        User = get_user_model()
        creators = (
            User.objects.filter(created_acts__isnull=False)
            .distinct()
            .order_by("last_name", "first_name", "email")
        )

        projects = []
        if Project is not None:
            projects = (
                Project.objects.filter(acts__isnull=False)
                .distinct()
                .order_by("full_code", "id")
            )

        return render(
            request,
            self.template_name,
            {
                "date_from": date_from,
                "date_to": date_to,
                "selected_creator_id": int(creator_id) if creator_id.isdigit() else None,
                "selected_project_id": int(project_id) if project_id.isdigit() else None,
                "q": q,
                "acts_count": qs.count(),
                "creators": creators,
                "projects": projects,
            },
        )


class ActDocxDownloadView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.view_act"

    def get(self, request: HttpRequest, uuid: str) -> HttpResponse:
        act = get_object_or_404(Act, uuid=uuid)

        # Собираем по текущему выбору, не возвращаем устаревший файл.
        try:
            paths = generate_act_docx(act)
        except DocxRenderError as e:
            return HttpResponse(f"DOCX ERROR: {e}", status=500, content_type="text/plain; charset=utf-8")

        if not paths:
            return HttpResponse("DOCX ERROR: файл не был создан.", status=500, content_type="text/plain; charset=utf-8")

        p = paths[0]
        return FileResponse(
            open(p, "rb"),
            as_attachment=True,
            filename=p.name,
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )


@method_decorator(xframe_options_sameorigin, name="dispatch")
class ActPrintView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.view_act"

    def post(self, request, uuid):
        from acts_app.services.print_bundle import build_print_bundle, MissingDocuments
        from acts_app.services.appendix_builder import AppendixBuilderError

        act = get_object_or_404(Act, uuid=uuid)
        try:
            pdf, sheets = build_print_bundle(act, request.POST.getlist("missing"))
        except MissingDocuments as exc:
            return JsonResponse({"missing": exc.args[0]}, status=409)
        except (AppendixBuilderError, DocxRenderError) as exc:
            return JsonResponse({"error": str(exc)}, status=422)
        except Exception:
            logging.getLogger(__name__).exception("Print bundle failed for %s", uuid)
            return JsonResponse({"error": "Не удалось собрать комплект. Проверьте данные акта, подписантов и доступность LibreOffice."}, status=500)
        response = FileResponse(pdf, content_type="application/pdf", filename=f"АОСР {act.number}.pdf")
        response["Cache-Control"] = "private, no-store"
        response["X-Print-Sheets"] = str(sheets)
        return response


class ActPdfPreviewView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """
    PDF preview (inline) для страницы деталей.
    Генерит DOCX при необходимости, затем конвертирует в PDF (кеш).
    """
    permission_required = "acts_app.view_act"

    def get(self, request: HttpRequest, uuid: str) -> HttpResponse:
        act = get_object_or_404(Act, uuid=uuid)

        try:
            paths = generate_act_docx(act)
            docx_path = paths[0] if paths else None
        except DocxRenderError as e:
            return HttpResponse(str(e), status=400, content_type="text/plain; charset=utf-8")

        if docx_path is None or not docx_path.exists():
            return HttpResponse("DOCX ERROR: файл не был создан.", status=500, content_type="text/plain; charset=utf-8")

        # 2) docx -> pdf (кеш)
        try:
            pdf_path = _docx_to_pdf_cached(Path(docx_path))
        except Exception as e:
            return HttpResponse(f"PDF ERROR: {e}", status=500, content_type="text/plain; charset=utf-8")

        resp = FileResponse(open(pdf_path, "rb"), content_type="application/pdf")

        safe_date = act.act_date.strftime("%d.%m.%Y") if act.act_date else ""
        download_name = f"Акт №{act.number} от {safe_date}.pdf".strip()

        resp["Content-Disposition"] = f'inline; filename="{download_name}"'
        return resp


class ActRegistryP3DocxDownloadView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.view_act"

    def get(self, request: HttpRequest, uuid: str) -> HttpResponse:
        act = get_object_or_404(Act, uuid=uuid)

        registry = (
            act.attachments
            .filter(type=AttachmentType.MATERIALS_REGISTRY)
            .order_by("-created_at", "-id")
            .first()
        )
        if not registry:
            return HttpResponse("Реестр П-3 не создан (материалов меньше 5 или приложения не пересобраны).", status=404)

        from acts_app.services.registry_p3_docx_generator import (
            get_registry_p3_docx_paths,
            generate_and_save_registry_p3_docx,
        )

        # 1) пробуем отдать уже сохранённый файл
        paths = get_registry_p3_docx_paths(act=act, registry=registry)
        for p in paths:
            if p.exists():
                return FileResponse(
                    open(p, "rb"),
                    as_attachment=True,
                    filename=p.name,
                    content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )

        # 2) если файла нет — генерим и отдаём
        try:
            paths = generate_and_save_registry_p3_docx(act=act, registry=registry)
        except DocxRenderError as e:
            return HttpResponse(f"DOCX ERROR: {e}", status=500, content_type="text/plain; charset=utf-8")

        if not paths:
            return HttpResponse("DOCX ERROR: файл не был создан.", status=500, content_type="text/plain; charset=utf-8")

        p = paths[0]
        return FileResponse(
            open(p, "rb"),
            as_attachment=True,
            filename=p.name,
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )


@method_decorator(xframe_options_sameorigin, name="dispatch")
class ActRegistryP3PdfPreviewView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.view_act"

    def get(self, request: HttpRequest, uuid: str) -> HttpResponse:
        act = get_object_or_404(Act, uuid=uuid)

        registry = (
            act.attachments
            .filter(type=AttachmentType.MATERIALS_REGISTRY)
            .order_by("-created_at", "-id")
            .first()
        )
        if not registry:
            return HttpResponse("Реестр П-3 не создан (материалов меньше 5 или приложения не пересобраны).", status=404)

        from acts_app.services.registry_p3_docx_generator import (
            get_registry_p3_docx_paths,
            generate_and_save_registry_p3_docx,
        )

        paths = get_registry_p3_docx_paths(act=act, registry=registry)
        docx_path = None
        for p in paths:
            if p.exists():
                docx_path = p
                break

        if docx_path is None:
            try:
                paths = generate_and_save_registry_p3_docx(act=act, registry=registry)
                docx_path = paths[0] if paths else None
            except DocxRenderError as e:
                return HttpResponse(f"DOCX ERROR: {e}", status=500, content_type="text/plain; charset=utf-8")

        if docx_path is None or not docx_path.exists():
            return HttpResponse("DOCX ERROR: файл не был создан.", status=500, content_type="text/plain; charset=utf-8")

        try:
            pdf_path = _docx_to_pdf_cached(Path(docx_path))
        except Exception as e:
            return HttpResponse(f"PDF ERROR: {e}", status=500, content_type="text/plain; charset=utf-8")

        resp = FileResponse(open(pdf_path, "rb"), content_type="application/pdf")

        date_value = registry.doc_date or act.work_end_date or act.act_date
        safe_date = date_value.strftime("%d.%m.%Y") if date_value else ""
        registry_no = (registry.doc_no or f"П-3.{act.number}").strip()
        download_name = f"Реестр №{registry_no} от {safe_date}.pdf".strip()

        resp["Content-Disposition"] = f'inline; filename="{download_name}"'
        return resp


class PassportOpenView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.view_act"

    def get(self, request, pk: int):
        from passports_app.models import Passport  # noqa

        p = get_object_or_404(Passport, pk=pk)

        if not p.file:
            return HttpResponse("FILE ERROR: у паспорта нет файла.", status=404,
                                content_type="text/plain; charset=utf-8")

        # storage локальный (FileSystemStorage), значит path должен быть
        try:
            path = p.file.path
        except Exception:
            return HttpResponse("FILE ERROR: не удалось получить путь к файлу.", status=500,
                                content_type="text/plain; charset=utf-8")

        resp = FileResponse(open(path, "rb"), content_type="application/pdf")
        resp["Content-Disposition"] = "inline"
        return resp


class ApprovalOpenView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.view_act"

    def get(self, request, pk: int):
        from approvals_app.models import Approval  # noqa

        a = get_object_or_404(Approval, pk=pk)

        if not a.file:
            return HttpResponse("FILE ERROR: у согласования нет файла.", status=404,
                                content_type="text/plain; charset=utf-8")

        try:
            path = a.file.path
        except Exception:
            return HttpResponse("FILE ERROR: не удалось получить путь к файлу.", status=500,
                                content_type="text/plain; charset=utf-8")

        # чаще всего это PDF
        resp = FileResponse(open(path, "rb"), content_type="application/pdf")
        resp["Content-Disposition"] = "inline"
        return resp


class ActAttachmentOpenView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "acts_app.view_act"

    def get(self, request, pk: int):
        from acts_app.models import ActAttachment  # noqa

        att = get_object_or_404(ActAttachment, pk=pk)

        if not getattr(att, "file", None):
            return HttpResponse("FILE ERROR: у документа нет файла.", status=404,
                                content_type="text/plain; charset=utf-8")

        try:
            path = att.file.path
        except Exception:
            return HttpResponse("FILE ERROR: не удалось получить путь к файлу.", status=500,
                                content_type="text/plain; charset=utf-8")

        resp = FileResponse(open(path, "rb"), content_type="application/pdf")
        resp["Content-Disposition"] = "inline"
        return resp
