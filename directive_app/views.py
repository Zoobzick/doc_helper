# directive_app/views.py

import re
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.db.models import CharField, F, Q, Value
from django.db.models.functions import Cast, Concat, Substr
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.generic import ListView, DetailView, CreateView, UpdateView

from authapp.registry_table import RegistryTableMixin, contains
from .forms import DirectiveForm, AuthorizationForm
from .models import Directive, Authorization, DirectiveShareLink, DirectiveType


@method_decorator(ensure_csrf_cookie, name="dispatch")
class DirectiveListView(LoginRequiredMixin, PermissionRequiredMixin, RegistryTableMixin, ListView):
    model = Directive
    template_name = "directive_app/directive_list.html"
    context_object_name = "directives"

    # стандартное право Django на просмотр модели Directive
    permission_required = "directive_app.view_directive"
    raise_exception = True

    rows_template = "directive_app/directive_rows.html"
    table_columns = ("doc_type", "number", "date", "issuer_organization__short_name", "is_active")
    default_column = 2
    default_desc = True

    def filter_table(self, qs, search):
        iso = Cast("date", CharField())
        qs = qs.alias(display_date=Concat(
            Substr(iso, 9, 2), Value("."), Substr(iso, 6, 2), Value("."), Substr(iso, 1, 4),
        ))
        condition = (contains("issuer_organization__short_name", search)
                     | contains("number", search.removeprefix("№").strip())
                     | Q(display_date__contains=search))
        for value, label in DirectiveType.choices:
            if search.lower() in label.lower():
                condition |= Q(doc_type=value)
        if search.lower() in "активен":
            condition |= Q(is_active=True)
        elif search.lower() in "неактивен":
            condition |= Q(is_active=False)
        return qs.filter(condition)

    def get_queryset(self):
        return (
            Directive.objects
            .select_related("issuer_organization")
            .only("uuid", "doc_type", "number", "date", "is_active", "pdf_file", "issuer_organization__short_name")
            .order_by("-date", "-pk")
        )


class DirectiveDetailView(LoginRequiredMixin, PermissionRequiredMixin, DetailView):
    model = Directive
    template_name = "directive_app/directive_detail.html"
    context_object_name = "directive"
    slug_field = "uuid"
    slug_url_kwarg = "uuid"

    permission_required = "directive_app.view_directive"
    raise_exception = True

    def get_queryset(self):
        return Directive.objects.select_related("issuer_organization")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["authorizations"] = (
            Authorization.objects
            .select_related("organization", "person", "directive")
            .filter(directive=self.object)
            .order_by("organization__short_name", "role", "person__last_name")
        )
        return ctx


class DirectiveCreateView(LoginRequiredMixin, PermissionRequiredMixin, CreateView):
    model = Directive
    form_class = DirectiveForm
    template_name = "directive_app/directive_upload.html"

    permission_required = "directive_app.add_directive"
    raise_exception = True

    def form_valid(self, form):
        obj = form.save()
        messages.success(self.request, "Документ-основание создан.")
        return redirect("directive_app:directive_detail", uuid=obj.uuid)


class DirectiveUpdateView(LoginRequiredMixin, PermissionRequiredMixin, UpdateView):
    model = Directive
    form_class = DirectiveForm
    template_name = "directive_app/directive_upload.html"
    slug_field = "uuid"
    slug_url_kwarg = "uuid"

    permission_required = "directive_app.change_directive"
    raise_exception = True

    def form_valid(self, form):
        obj = form.save()
        messages.success(self.request, "Документ-основание обновлён.")
        return redirect("directive_app:directive_detail", uuid=obj.uuid)


class AuthorizationCreateView(LoginRequiredMixin, PermissionRequiredMixin, CreateView):
    model = Authorization
    form_class = AuthorizationForm
    template_name = "directive_app/authorization_form.html"

    # добавление полномочия
    permission_required = "directive_app.add_authorization"
    raise_exception = True

    def dispatch(self, request, *args, **kwargs):
        self.directive = get_object_or_404(Directive, uuid=kwargs["directive_uuid"])
        return super().dispatch(request, *args, **kwargs)

    def get_initial(self):
        initial = super().get_initial()
        initial["organization"] = self.directive.issuer_organization
        initial["valid_from"] = self.directive.date
        return initial

    def form_valid(self, form):
        obj = form.save(commit=False)
        obj.directive = self.directive
        obj.save()
        messages.success(self.request, "Полномочие добавлено.")
        return redirect("directive_app:directive_detail", uuid=self.directive.uuid)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["directive"] = self.directive
        return ctx


class AuthorizationUpdateView(LoginRequiredMixin, PermissionRequiredMixin, UpdateView):
    model = Authorization
    form_class = AuthorizationForm
    template_name = "directive_app/authorization_form.html"
    slug_field = "uuid"
    slug_url_kwarg = "uuid"

    permission_required = "directive_app.change_authorization"
    raise_exception = True

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["directive"] = self.object.directive  # <-- ВОТ ЭТО
        return ctx

    def form_valid(self, form):
        obj = form.save()
        messages.success(self.request, "Полномочие обновлено.")
        return redirect(
            "directive_app:directive_detail",
            uuid=obj.directive.uuid,
        )


class DirectiveOpenView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "directive_app.view_directive"
    raise_exception = True

    def get(self, request, uuid):
        directive = get_object_or_404(Directive, uuid=uuid)
        if not directive.pdf_file:
            raise Http404("Файл не прикреплён.")
        return FileResponse(directive.pdf_file.open("rb"), content_type="application/pdf")


class DirectiveDownloadView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "directive_app.view_directive"
    raise_exception = True

    def get(self, request, uuid):
        directive = get_object_or_404(Directive, uuid=uuid)
        if not directive.pdf_file:
            raise Http404("Файл не прикреплён.")

        org = directive.issuer_organization.short_name if directive.issuer_organization else ""
        date_str = directive.date.strftime("%d.%m.%Y")

        def safe(s: str) -> str:
            return re.sub(r"[\\/:*?\"<>|]+", "_", s).strip()

        filename = safe(f"№{directive.number} от {date_str} ({org}).pdf")

        resp = FileResponse(directive.pdf_file.open("rb"), content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="{filename}"'
        return resp


class DirectiveShareLinkCreateView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "directive_app.view_directive"
    raise_exception = True

    def post(self, request, uuid):
        directive = get_object_or_404(Directive, uuid=uuid)
        if not directive.pdf_file:
            return JsonResponse({"error": "file_missing"}, status=400)

        ttl_hours = getattr(settings, "DIRECTIVE_SHARE_LINK_TTL_HOURS", 24)
        link = DirectiveShareLink.objects.create(
            directive=directive,
            created_by=request.user,
            expires_at=timezone.now() + timedelta(hours=float(ttl_hours)),
        )
        url = request.build_absolute_uri(
            reverse("directive_app:directive_shared_open", kwargs={"token": link.token})
        )
        return JsonResponse({"url": url, "expires_at": link.expires_at.isoformat()})


class DirectiveSharedOpenView(View):
    def get(self, request, token):
        link = get_object_or_404(
            DirectiveShareLink.objects.select_related("directive"),
            token=token,
            revoked_at__isnull=True,
            expires_at__gt=timezone.now(),
        )
        directive = link.directive
        if not directive.pdf_file:
            raise Http404("Файл не прикреплён.")

        DirectiveShareLink.objects.filter(pk=link.pk).update(
            access_count=F("access_count") + 1,
            last_accessed_at=timezone.now(),
        )
        filename = f"{directive.get_doc_type_display()} №{directive.number} от {directive.date:%d.%m.%Y}.pdf"
        return FileResponse(
            directive.pdf_file.open("rb"),
            content_type="application/pdf",
            filename=filename,
        )


class DirectiveDeleteView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "directive_app.delete_directive"
    raise_exception = True

    def post(self, request, uuid):
        directive = get_object_or_404(Directive, uuid=uuid)

        if directive.pdf_file:
            directive.pdf_file.delete(save=False)

        directive.delete()

        messages.success(request, "Приказ удалён.")
        return redirect("directive_app:directive_list")
