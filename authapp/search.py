"""Поиск в доступных реестрах. Сначала права и фильтры, затем счётчики и выдача."""
import re
from functools import reduce
from operator import or_

from django.contrib.auth.decorators import login_required
from django.db.models import Case, CharField, Count, F, Max, Min, Q, Value, When, Window
from django.db.models.functions import Cast, Concat
from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from acts_app.models import Act, ActAttachment, Aook, AookProtocolItem, AttachmentType
from approvals_app.models import Approval
from directive_app.models import Directive, DirectiveType
from documents_app.models import DocumentBatch
from orgs_app.models import Organization
from passports_app.models import Passport
from projects_app.models import Project
from .registry_table import contains


PAGE_SIZE = 12
PREVIEW = 3
IDENTIFIERS = {
    "acts": ("number",), "aook": ("number",), "projects": ("full_code",),
    "passports": ("document_number",), "directives": ("number",),
    "organizations": ("inn", "ogrn"), "batches": ("batch_number", "letter_number"),
}


def matches(words, fields):
    condition = Q()
    for word in words:
        condition &= reduce(or_, (contains(field, word) for field in fields))
    return condition


def entry(url, title, *details):
    return {"url": url, "title": title, "detail": " · ".join(str(x) for x in details if x)}


def number(value):
    return f"№ {value}" if value else "Без номера"


def priority(fields, query):
    exact = reduce(or_, (Q(**{f"{field}__iexact": query}) for field in fields))
    prefix = reduce(or_, (Q(**{f"{field}__istartswith": query}) for field in fields))
    return Case(When(exact, then=Value(0)), When(prefix, then=Value(1)), default=Value(2))


def registries(user, words, scope):
    can = user.has_perm

    def requested(key):
        return not scope or scope == key

    def rows(qs, fields, columns, **related):
        # Один JOIN на связь: слова ФИО должны относиться к одному человеку.
        qs = qs.filter(matches(words, fields)).order_by()
        return qs.values("pk", *columns).annotate(**related)

    if requested("acts") and can("acts_app.view_act"):
        yield "acts", "АОСР", rows(
            Act.objects, ("number", "work_name", "projects__full_code"),
            ("uuid", "number", "work_name", "act_date"), code=Min("projects__full_code"),
        ), lambda r: entry(reverse("acts_app:act_detail", args=[r["uuid"]]),
                          number(r["number"]), r["act_date"].strftime("%d.%m.%Y"), r["code"], r["work_name"])

    if requested("aook") and can("acts_app.view_act"):
        yield "aook", "АООК", rows(
            Aook.objects, ("number", "work_name", "project__full_code"),
            ("uuid", "number", "act_date", "work_name", "project__full_code"),
        ), lambda r: entry(reverse("acts_app:aook_detail", args=[r["uuid"]]),
                          number(r["number"]), r["act_date"].strftime("%d.%m.%Y"), r["project__full_code"], r["work_name"])

    detail = can("projects_app.view_project_detail_page")
    if requested("projects") and (detail or can("projects_app.view_projects_page")):
        fields = ["full_code", "revisions__revision"]
        columns = ["full_code"]
        if detail:
            fields += ["construction", "address"]
            columns += ["construction", "address"]
        condition = matches(words, fields)
        if not detail:
            condition &= Q(revisions__is_latest=True)
        projects = Project.objects.filter(condition).order_by().values("pk", *columns).annotate(
            latest=Max("revisions__revision", filter=Q(revisions__is_latest=True)),
            revision=Max("revisions__revision"),
        )

        def project(r):
            url = (reverse("projects:project_detail", args=[r["pk"]]) if detail
                   else reverse("projects:projects_list") + f"?item={r['pk']}")
            revision = r["latest"] or r["revision"]
            label = f"Ревизия {revision}" if revision else ""
            if r["latest"]:
                label += " · актуальная"
            return entry(url, r["full_code"] or f"Проект № {r['pk']}", label, r.get("construction"), r.get("address"))

        yield "projects", "Проекты", projects, project

    if requested("passports") and can("passports_app.view_passport"):
        yield "passports", "Паспорта", rows(
            Passport.objects, ("document_number", "document_name", "material__name", "original_name"),
            ("document_number", "document_name", "material__name", "original_name", "document_date_text"),
        ), lambda r: entry(reverse("passports:passport_detail", args=[r["pk"]]),
                          f"{r['document_name'] or 'Паспорт'} {number(r['document_number'])}",
                          r["material__name"], r["document_date_text"], r["original_name"])

    statuses = []
    if can("approvals_app.view_approvals_done_page"):
        statuses.append(Approval.Status.DONE)
    if can("approvals_app.view_approvals_pending_page"):
        statuses.append(Approval.Status.PENDING)
    if requested("approvals") and statuses:
        def approval(r):
            done = r["status"] == Approval.Status.DONE
            url = reverse("approvals:done" if done else "approvals:pending")
            return entry(f"{url}?item={r['pk']}", r["project__full_code"] or "Общее согласование",
                         "Согласовано" if done else "На согласовании", r["construction"], r["description"])

        yield "approvals", "Согласования", rows(
            Approval.objects.filter(status__in=statuses), ("project__full_code", "construction", "description"),
            ("status", "project__full_code", "construction", "description"),
        ), approval

    if requested("directives") and can("directive_app.view_directive"):
        person = "authorizations__person__"
        names = [person + field for field in ("last_name", "first_name", "middle_name")]
        yield "directives", "Приказы", rows(
            Directive.objects, ("number", "issuer_organization__short_name", *names),
            ("uuid", "number", "doc_type", "issuer_organization__short_name"),
            person_name=Min(Concat(names[0], Value(" "), names[1], Value(" "), names[2])),
        ), lambda r: entry(reverse("directive_app:directive_detail", args=[r["uuid"]]),
                          f"{DirectiveType(r['doc_type']).label} {number(r['number'])}",
                          r["person_name"].strip(), r["issuer_organization__short_name"])

    if requested("organizations") and can("orgs_app.view_organization"):
        yield "organizations", "Организации", rows(
            Organization.objects, ("short_name", "full_name", "inn", "ogrn"),
            ("uuid", "short_name", "full_name", "inn", "ogrn"),
        ), lambda r: entry(reverse("orgs_app:organization_detail", args=[r["uuid"]]),
                          r["short_name"] or r["full_name"], f"ИНН {r['inn']}" if r["inn"] else "",
                          r["full_name"], r["ogrn"])

    if requested("batches") and can("documents_app.view_documentbatch"):
        yield "batches", "Комплекты ИД", rows(
            DocumentBatch.objects.annotate(batch_number=Cast("pk", CharField())),
            ("batch_number", "title", "letter_number", "batch_projects__project__full_code"),
            ("title", "letter_number"), code=Min("batch_projects__project__full_code"),
        ), lambda r: entry(reverse("documents:id_handover_batch_detail", args=[r["pk"]]),
                          f"№ {r['pk']} · {r['title'] or 'Без названия'}", r["letter_number"], r["code"])

    if requested("protocols") and can("acts_app.view_act"):
        # Отдельные источники с общей нумерацией страниц. Ссылка ведёт в содержащий протокол акт.
        attachments = ActAttachment.objects.filter(
            Q(type=AttachmentType.TEST_PROTOCOL) | ~Q(original_state=ActAttachment.OriginalState.IGNORE)
        )
        protocols = attachments.filter(matches(words, ("doc_no", "title", "act__number"))).order_by().values(
            "pk", rank=priority(("doc_no",), " ".join(words)), source=Value("АОСР"), ref=F("doc_no"), caption=F("title"),
            parent=F("act__uuid"), parent_no=F("act__number"),
        )
        aook_protocols = AookProtocolItem.objects.filter(
            matches(words, ("document_number", "document_name", "aook__number"))
        ).order_by().values(
            "pk", rank=priority(("document_number",), " ".join(words)), source=Value("АООК"), ref=F("document_number"), caption=F("document_name"),
            parent=F("aook__uuid"), parent_no=F("aook__number"),
        )

        def protocol(r):
            route = "acts_app:act_detail" if r["source"] == "АОСР" else "acts_app:aook_detail"
            return entry(reverse(route, args=[r["parent"]]), r["caption"] or "Протокол",
                         number(r["ref"]), f"{r['source']} {number(r['parent_no'])}")

        yield "protocols", "Протоколы", protocols.union(aook_protocols, all=True), protocol


@never_cache
@login_required
@require_GET
def search(request):
    query = " ".join(request.GET.get("q", "").split())
    scope = request.GET.get("scope", "")
    page = request.GET.get("page", "1")
    if len(query) < 2:
        return JsonResponse({"groups": []})
    query = " ".join(query.replace("№", " ").split())
    words = query.split()
    if not words or (len(query) < 2 and not query.isdigit()):
        return JsonResponse({"groups": []})
    if len(query) > 120 or len(words) > 10 or "\x00" in query or not re.fullmatch(r"[1-9][0-9]{0,5}", page):
        return JsonResponse({"error": "Введите до 10 слов и не более 120 символов."}, status=400)
    limit = PAGE_SIZE if scope else PREVIEW
    offset = (int(page) - 1) * limit if scope else 0
    groups = []
    for key, label, qs, format_row in registries(request.user, words, scope):
        if key == "protocols":
            total = qs.count()
            results = list(qs.order_by("rank", "-pk", "source")[offset:offset + limit]) if offset < total else []
        else:
            ordering = [priority(IDENTIFIERS[key], query)] if key in IDENTIFIERS else []
            results = list(qs.annotate(matches_total=Window(Count("*"))).order_by(*ordering, "-pk")[offset:offset + limit])
            total = results[0]["matches_total"] if results else 0
        if results:
            groups.append({"key": key, "label": label, "total": total,
                           "items": [format_row(row) for row in results], "more": offset + limit < total})
    return JsonResponse({"groups": groups})
