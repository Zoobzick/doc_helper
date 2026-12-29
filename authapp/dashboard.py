"""Очереди и последние созданные документы из доступных реестров."""
from django.urls import reverse


RECENT_LIMIT = 7


def workspace_data(user):
    queues = []
    recent = []
    drafts = []

    def queue(label, count, icon, url):
        queues.append({"label": label, "count": count, "icon": icon, "url": url})

    def document(kind, title, description, created, icon, url):
        recent.append({"kind": kind, "title": title, "description": description,
                       "created": created, "icon": icon, "url": url})

    if user.has_perm("acts_app.view_act"):
        from acts_app.models import Act, ActStatus

        unfinished = Act.objects.filter(status=ActStatus.DRAFT)
        queue("Черновики АОСР", unfinished.count(), "pencil-square",
              reverse("acts_app:act_list") + "?tab=aosr&status=DRAFT")
        drafts = list(unfinished.filter(created_by=user).only(
            "uuid", "number", "work_name", "updated_at",
        ).order_by("-updated_at", "-pk")[:3])
        for act in Act.objects.only("uuid", "number", "work_name", "created_at").order_by(
            "-created_at", "-pk",
        )[:RECENT_LIMIT]:
            document("АОСР", act.number, act.work_name, act.created_at,
                     "file-earmark-text", reverse("acts_app:act_detail", args=[act.uuid]))

    if user.has_perm("passports_app.view_passport"):
        from passports_app.models import Passport

        queue("Паспорта к уточнению", Passport.objects.filter(needs_review=True).count(),
              "file-earmark-check", reverse("passports:passports_list") + "?needs_review=1&reset=1")
        passports = Passport.objects.select_related("material").only(
            "document_number", "document_name", "material__name", "created_at",
        ).order_by("-created_at", "-pk")[:RECENT_LIMIT]
        for item in passports:
            document("Паспорт", item.document_number or "Без номера",
                     item.material.name if item.material else item.document_name, item.created_at,
                     "file-earmark-check", reverse("passports:passport_detail", args=[item.pk]))

    if user.has_perm("approvals_app.view_approvals_pending_page"):
        from approvals_app.models import Approval

        queue("На согласовании", Approval.objects.filter(status=Approval.Status.PENDING).count(),
              "hourglass-split", reverse("approvals:pending"))

    if user.has_perm("documents_app.view_documentbatch"):
        from documents_app.models import DocumentBatch, DocumentBatchProjectReviewStatus as Review

        # Как в DocumentBatchListView: проверка не начата ни по одному шифру.
        unstarted = DocumentBatch.objects.exclude(
            batch_projects__review_status__in=[Review.IN_PROGRESS, Review.REVIEWED],
        )
        queue("Комплекты к проверке", unstarted.count(), "folder2-open",
              reverse("documents:id_handover_batch_list") + "?status=needs_review")
        for batch in DocumentBatch.objects.only("title", "created_at").order_by("-created_at", "-pk")[:RECENT_LIMIT]:
            document("Комплект", f"№ {batch.pk}", batch.title or "Без названия", batch.created_at,
                     "folder2-open", reverse("documents:id_handover_batch_detail", args=[batch.pk]))

    recent.sort(key=lambda item: item["created"], reverse=True)
    return {"queues": queues, "recent": recent[:RECENT_LIMIT], "drafts": drafts}
