"""Разделы меню и текущая ветка для всех страниц рабочего пространства."""
from django import template

register = template.Library()


@register.simple_tag
def workspace_menu(request):
    user = request.user
    match = getattr(request, "resolver_match", None)
    # У актов имя приложения acts_app отличается от экземпляра namespace acts.
    namespace = match.app_name if match else ""
    name = match.url_name if match else ""
    route = f"{namespace}:{name}"
    groups = []

    def section(title):
        groups.append({"title": title, "entries": []})

    def add(icon, label, target, active=None, children=None):
        if children is not None and not children:
            return
        groups[-1]["entries"].append({
            "icon": icon, "label": label, "target": target,
            "active": route == target if active is None else active,
            "children": children, "current": route == target,
        })

    def links(*items):
        return [{"target": url, "label": label, "current": route == url}
                for allowed, url, label in items if allowed]

    can = user.has_perm
    cleanup = name in ("delete_all_passports", "delete_all_projects")
    section("Работа")
    add("grid", "Рабочий стол", "authapp:home")
    if not user.is_authenticated:
        return groups

    acts = can("acts_app.view_act")
    add("file-earmark-text", "Акты", None, namespace == "acts_app", links(
        (acts, "acts_app:act_list", "Все акты"),
        (can("acts_app.add_act"), "acts_app:act_create", "Создать АОСР"),
        (acts, "acts_app:protocol_list", "Протоколы"),
        (acts, "acts_app:appendix_search", "Поиск приложений"),
        (acts, "acts_app:act_bulk_export", "Выгрузка за период"),
    ))
    if can("journals_app.view_entry"):
        add("journal-text", "Общий журнал работ", "journals:ojr", namespace == "journals")
    add("folder2-open", "Комплекты ИД", None, namespace == "documents", links(
        (can("documents_app.view_documentbatch"), "documents:id_handover_batch_list", "Список комплектов"),
        (can("documents_app.add_documentbatch"), "documents:id_handover_master", "Создать комплект"),
        (can("documents_app.view_box_label_page"), "documents:box_label_page", "Наклейка на коробку"),
    ))
    if can("transport_app.view_transportrequest"):
        add("truck", "Автотранспорт", "transport:list", namespace == "transport")

    section("Документация")
    if can("passports_app.view_passport"):
        add("file-earmark-check", "Паспорта", "passports:passports_list", namespace == "passports" and not cleanup)
    elif can("passports_app.add_passport"):
        add("file-earmark-plus", "Добавить паспорта", "passports:passports_add")
    if can("projects_app.view_projects_page"):
        add("layers", "Проекты", "projects:projects_list", namespace == "projects" and not cleanup)
    add("check2-square", "Согласования", None, namespace == "approvals", links(
        (can("approvals_app.view_approvals_done_page"), "approvals:done", "Согласованные"),
        (can("approvals_app.view_approvals_pending_page"), "approvals:pending", "На согласовании"),
    ))

    section("Участники")
    if can("directive_app.view_directive"):
        add("person-badge", "Приказы", "directive_app:directive_list", namespace == "directive_app")
    add("buildings", "Организации", None, namespace == "orgs_app", links(
        (can("orgs_app.view_organization"), "orgs_app:organization_list", "Организации"),
        (can("orgs_app.view_person"), "orgs_app:person_list", "Люди"),
        (can("orgs_app.view_personnrs"), "orgs_app:personnrs_list", "НРС"),
    ))

    if user.is_staff or user.is_superuser:
        section("Система")
        add("gear", "Администрирование", None, cleanup or namespace in ("statistics_app", "backup_app"), links(
            (user.is_staff, "statistics_app:dashboard", "Статистика"),
            (user.is_staff, "backup_app:backup_list", "Бэкапы"),
            (user.is_staff, "admin:index", "Админка Django"),
            (user.is_superuser, "passports:delete_all_passports", "Очистка паспортов"),
            (user.is_superuser, "projects:delete_all_projects", "Очистка проектов"),
        ))
    return [group for group in groups if group["entries"]]
