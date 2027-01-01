"""Единая выборка для экрана, расшифровок и выгрузки АОСР."""
from calendar import monthrange
from datetime import date, timedelta

from django.core.paginator import Paginator
from django.db.models import Count, Exists, Max, Min, OuterRef, Prefetch, Q, Sum
from django.db.models.functions import TruncDate, TruncMonth, TruncYear
from django.utils import timezone

from acts_app.models import Act, ActApprovalItem, ActMaterialItem, ActStatus
from approvals_app.models import Approval
from projects_app.models import Project

from .forms import FEATURES, project_label


def report_records(acts):
    return acts.only(
        "uuid", "number", "act_date", "act_month", "act_year", "created_at", "created_by_id",
        "work_name", "status", "sheets_total",
    ).prefetch_related(Prefetch("projects", queryset=Project.objects.only("full_code"))).order_by("-created_at", "-pk")


def conditions():
    materials = ActMaterialItem.objects.filter(act_id=OuterRef("pk"))
    pending = Approval.objects.filter(status=Approval.Status.PENDING)
    return {
        "no_project": ~Exists(Act.projects.through.objects.filter(act_id=OuterRef("pk"))),
        "no_author": Q(created_by_id__isnull=True),
        "no_sheets": Q(sheets_total=0),
        "manual": Exists(materials.filter(passport_id=None)),
        "review": Exists(materials.filter(passport__needs_review=True)),
        "pending": (
            Exists(ActApprovalItem.objects.filter(act_id=OuterRef("pk"), approval__in=pending))
            | Exists(Act.approvals.through.objects.filter(act_id=OuterRef("pk"), approval__in=pending))
        ),
    }


def filter_acts(data):
    # Связи 1:N не должны умножать ни количество актов, ни сумму листов.
    acts = Act.objects.all()
    start, end = data["date_from"], data["date_to"]
    if start:
        acts = acts.filter(Q(act_year__gt=start.year) | Q(act_year=start.year, act_month__gte=start.month))
    if end:
        acts = acts.filter(Q(act_year__lt=end.year) | Q(act_year=end.year, act_month__lte=end.month))
    if data["created_by"]:
        acts = acts.filter(created_by_id=None if data["created_by"] == "none" else data["created_by"])
    if data["project"]:
        acts = acts.filter(projects=None if data["project"] == "none" else data["project"])
    if data["status"]:
        acts = acts.filter(status=data["status"])
    if data["feature"]:
        acts = acts.filter(conditions()[data["feature"]])
    if data["q"]:
        q = data["q"]
        codes = Act.projects.through.objects.filter(act_id=OuterRef("pk"), project__full_code__icontains=q)
        acts = acts.filter(Q(number__icontains=q) | Q(work_name__icontains=q) | Exists(codes))
    return acts


def created_between(acts, start, end):
    if start:
        acts = acts.filter(created_at__date__gte=start)
    if end:
        acts = acts.filter(created_at__date__lte=end)
    return acts


def metrics():
    return {
        "total": Count("pk"),
        "sheets": Sum("sheets_total", default=0),
        **{status.name.lower(): Count("pk", filter=Q(status=status)) for status in ActStatus},
    }


def breakdown(rows, group, labels=None):
    rows = list(rows)
    for row in rows:
        key = row[group]
        row["key"] = key or "none"
        if labels is not None:
            row["label"] = labels.get(key) or "Без автора"
        else:
            row["label"] = project_label(key, row["projects__full_code"]) if key else "Без проекта"
        row["percent"] = round(row["final"] * 100 / row["total"], 1)
    return rows


def activity(acts, data, totals, authors):
    if not totals["total"]:
        return [], "", {}
    start = data["created_from"] or timezone.localdate(totals["first"])
    end = data["created_to"] or timezone.localdate(totals["last"])
    days = (end - start).days + 1
    months = (end.year - start.year) * 12 + end.month - start.month + 1
    unit = data["period_group"] or ("day" if days <= 62 else "month")
    if unit == "day" and days > 366:
        unit = "month"
    if unit == "month" and months > 240:
        unit = "year"
    trunc, caption, fmt = {
        "day": (TruncDate, "По дням", "%d.%m.%Y"),
        "month": (TruncMonth, "По месяцам", "%m.%Y"),
        "year": (TruncYear, "По годам", "%Y"),
    }[unit]
    grouped = acts.annotate(bucket=trunc("created_at")).values("bucket", "created_by_id").annotate(
        total=Count("pk"), sheets=Sum("sheets_total"),
    ).order_by()
    # Ограничиваем число рядов графика, сохраняя всех авторов в таблице.
    top = {row["key"]: row["label"] for row in authors[:7]}
    if len(authors) > len(top):
        top["other"] = "Остальные"
    buckets = {}
    for item in grouped:
        bucket = item["bucket"]
        if unit != "day":
            bucket = bucket.date()
        row = buckets.setdefault(bucket, {"total": 0, "sheets": 0, "counts": {}})
        key = item["created_by_id"] or "none"
        row["counts"][key] = item["total"]
        row["total"] += item["total"]
        row["sheets"] += item["sheets"]

    cursor = start
    rows = []
    while cursor <= end:
        first = last = cursor
        if unit == "month":
            first = cursor.replace(day=1)
            last = cursor.replace(day=monthrange(cursor.year, cursor.month)[1])
        elif unit == "year":
            first = cursor.replace(month=1, day=1)
            last = cursor.replace(month=12, day=31)
        values = buckets.get(first, {"total": 0, "sheets": 0, "counts": {}})
        rows.append(dict(values, label=cursor.strftime(fmt), start=cursor.isoformat(), end=min(last, end).isoformat()))
        if last >= end:
            break
        cursor = last + timedelta(days=1)
    def series(row, key):
        if key == "other":
            return sum(count for author, count in row["counts"].items() if author not in top)
        return row["counts"].get(key, 0)

    chart = {
        "labels": [r["label"] for r in rows],
        "datasets": [{"label": label, "data": [series(r, key) for r in rows]}
                     for key, label in top.items()],
    }
    return rows, caption, chart


def build_report(form, *, export=False):
    data = form.cleaned_data
    base = filter_acts(data)
    start, end = data["created_from"], data["created_to"]
    acts = created_between(base, start, end)
    totals = acts.aggregate(
        **metrics(), first=Min("created_at"), last=Max("created_at"),
        **{key: Count("pk", filter=condition) for key, condition in conditions().items()},
    )
    totals["percent"] = round(totals["final"] * 100 / totals["total"], 1) if totals["total"] else None
    author_rows = acts.values("created_by_id").annotate(**metrics()).order_by("-total", "created_by_id")
    authors = breakdown(author_rows, "created_by_id", form.authors)
    project_rows = acts.values("projects__pk", "projects__full_code").annotate(
        **metrics()
    ).order_by("-total", "projects__pk")
    project_page = None
    if not export:
        project_page = Paginator(project_rows, 50).get_page(form.data.get("projects_page"))
        project_rows = project_page.object_list
    projects = breakdown(project_rows, "projects__pk")
    work_months = list(acts.values("act_year", "act_month").annotate(**metrics()).order_by("-act_year", "-act_month"))
    for row in work_months:
        row["key"] = f"{row['act_year']:04d}-{row['act_month']:02d}"
        row["label"] = f"{row['act_month']:02d}.{row['act_year']}"
        row["percent"] = round(row["final"] * 100 / row["total"], 1)
    periods, caption, chart = activity(acts, data, totals, authors)
    previous = None
    if start and end and start.toordinal() > (end - start).days + 1:
        previous_start = start - (end - start) - timedelta(days=1)
        previous_end = start - timedelta(days=1)
        previous = created_between(base, previous_start, previous_end).aggregate(**metrics())
        previous.update(start=previous_start, end=previous_end, change=totals["total"] - previous["total"],
                        sheets_change=totals["sheets"] - previous["sheets"])
    return {
        "acts": acts, "totals": totals, "authors": authors, "projects": projects, "work_months": work_months,
        "features": [(key, label, totals[key]) for key, label in FEATURES.items()],
        "periods": periods, "group_label": caption, "chart": chart, "previous": previous,
        "project_page": project_page,
        "project_count": (project_page.paginator.count if project_page is not None else len(projects))
                         - int(bool(totals["no_project"])),
        "author_count": sum(row["key"] != "none" for row in authors),
        "range_start": start or totals["first"], "range_end": end or totals["last"],
        "statuses": [(s.value, s.label, totals[s.name.lower()]) for s in ActStatus],
    }
