from __future__ import annotations

from django.shortcuts import render


ERROR_CONTEXT = {
    400: {
        "title": "Некорректный запрос",
        "headline": "Запрос пришел в таком виде, что сервер вежливо отступил.",
        "description": "Вернитесь к форме и проверьте заполненные поля.",
        "tone": "warning",
        "primary_label": "На главную",
        "primary_icon": "bi-house-door",
        "primary_href": "/",
        "secondary_label": "Назад",
        "secondary_icon": "bi-arrow-left",
        "secondary_action": "back",
    },
    403: {
        "title": "Доступ ограничен",
        "headline": "Дверь закрыта, ключи у администратора.",
        "description": "У вас нет доступа к этой странице. Если доступ нужен для работы, обратитесь к администратору.",
        "image": "assets/img/errors/error-403.png",
        "tone": "warning",
        "primary_label": "На главную",
        "primary_icon": "bi-house-door",
        "primary_href": "/",
        "secondary_label": "Назад",
        "secondary_icon": "bi-arrow-left",
        "secondary_action": "back",
    },
    404: {
        "title": "Страница не найдена",
        "headline": "Кажется, этой страницы нет даже в параллельной вселенной.",
        "description": "Проверьте адрес или найдите документ в реестре.",
        "image": "assets/img/errors/error-404.png",
        "tone": "info",
        "primary_label": "На главную",
        "primary_icon": "bi-house-door",
        "primary_href": "/",
        "secondary_label": "Назад",
        "secondary_icon": "bi-arrow-left",
        "secondary_action": "back",
    },
    500: {
        "title": "Ошибка сервера",
        "headline": "Сервер споткнулся и упал, но скоро встанет.",
        "description": "Не удалось открыть страницу. Повторите попытку через несколько минут.",
        "image": "assets/img/errors/error-500.png",
        "tone": "danger",
        "primary_label": "Попробовать снова",
        "primary_icon": "bi-arrow-clockwise",
        "primary_action": "reload",
        "secondary_label": "На главную",
        "secondary_icon": "bi-house-door",
        "secondary_href": "/",
    },
}


def _render_error(request, status: int, **overrides):
    context = {
        "status_code": status,
        **ERROR_CONTEXT[status],
        **overrides,
    }
    if request.method not in {"GET", "HEAD"} and status in {400, 500}:
        context.update(
            show_guidance=True,
            description="Сохранение не подтверждено. Проверьте результат в реестре перед повторной отправкой.",
            primary_action=None, primary_href="/", primary_label="На главную", primary_icon="bi-house-door",
            secondary_action="back", secondary_label="Назад", secondary_icon="bi-arrow-left",
        )
    response = render(request, "errors/status.html", context, status=status)
    response["Cache-Control"] = "no-store"
    return response


def bad_request(request, exception=None):
    return _render_error(request, 400)


def permission_denied(request, exception=None):
    return _render_error(request, 403)


def page_not_found(request, exception=None):
    return _render_error(request, 404)


def server_error(request):
    return _render_error(request, 500)


def csrf_failure(request, reason=""):
    return _render_error(
        request, 403, title="Не удалось проверить сеанс", headline="Форма не отправлена.", show_guidance=True,
        description="Вернитесь к форме и скопируйте введённые данные. Обновите страницу и войдите снова, если потребуется.",
    )
