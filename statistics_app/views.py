from datetime import timedelta

from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views import View

from acts_app.models import Act
from authapp.registry_table import contains

from .export import export_report
from .forms import StatisticsFilters, project_label, report_projects
from .report import build_report, report_records


class StatisticsDashboardView(LoginRequiredMixin, UserPassesTestMixin, View):
    template_name = "statistics_app/dashboard.html"

    def test_func(self):
        return self.request.user.is_staff

    def get(self, request):
        if request.GET.get("lookup") == "projects":
            term = request.GET.get("q", "").strip()
            page = request.GET.get("page", "1")
            if not (page.isascii() and page.isdigit() and len(page) <= 6) or len(term) > 128 or "\x00" in term:
                return JsonResponse({"results": []}, status=400)
            offset = max(0, int(page) - 1) * 25
            projects = report_projects()
            if term:
                projects = projects.filter(contains("full_code", term))
            rows = list(projects[offset:offset + 26])
            results = [{"id": pk, "text": project_label(pk, code)} for pk, code in rows[:25]]
            if not offset and not term:
                results.insert(0, {"id": "none", "text": "Без проекта"})
            return JsonResponse({"results": results, "pagination": {"more": len(rows) > 25}})
        can_view = request.user.has_perm("acts_app.view_act")
        exporting = request.GET.get("export") == "xlsx"
        if exporting and not can_view:
            raise PermissionDenied
        form = StatisticsFilters(request.GET)
        today = timezone.localdate()
        context = {
            "form": form, "today": today.isoformat(), "can_view": can_view,
            "presets": [(label, start.isoformat()) for label, start in (
                ("Сегодня", today), ("7 дней", today - timedelta(days=6)),
                ("30 дней", today - timedelta(days=29)), ("С начала месяца", today.replace(day=1)),
            )],
        }
        if not form.is_valid():
            if exporting:
                return HttpResponseBadRequest("Проверьте параметры отчёта.")
            return render(request, self.template_name, context)

        report = build_report(form, export=exporting)
        if exporting:
            return export_report(report, form)
        if can_view:
            acts = report_records(report["acts"])
            page = Paginator(acts, 25).get_page(request.GET.get("page"))
            for act in page:
                act.author_label = form.authors.get(act.created_by_id, "Без автора")
            context["page"] = page
        context.update(report, total_all_time=Act.objects.count(), selected_filters=list(form.selected()))
        return render(request, self.template_name, context)
