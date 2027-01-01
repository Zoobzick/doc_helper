from collections import Counter

from django import forms
from django.contrib.auth import get_user_model

from acts_app.models import Act, ActStatus
from projects_app.models import Project


FEATURES = {
    "no_project": "Без проекта",
    "no_author": "Без автора",
    "no_sheets": "Без листов приложений",
    "manual": "Ручной ввод материалов",
    "review": "Паспорт требует проверки",
    "pending": "На согласовании",
}


def report_projects():
    return Project.objects.filter(
        pk__in=Act.projects.through.objects.values("project_id")
    ).order_by("full_code", "pk").values_list("pk", "full_code")


def project_label(pk, code):
    return code or f"Проект № {pk}"


def author_name(user):
    if user is None:
        return "Без автора"
    return " ".join(filter(None, (user.last_name, user.first_name))).strip() or user.email or user.username


def month_field(label):
    return forms.DateField(
        label=label, required=False, input_formats=["%Y-%m", "%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m", attrs={"type": "month", "placeholder": "ГГГГ-ММ"}),
    )


def day_field(label):
    return forms.DateField(
        label=label, required=False, input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )


class StatisticsFilters(forms.Form):
    created_from = day_field("Созданы с")
    created_to = day_field("Созданы по")
    created_by = forms.ChoiceField(label="Автор", required=False)
    project = forms.ChoiceField(label="Проект", required=False)
    date_from = month_field("Месяц работ с")
    date_to = month_field("Месяц работ по")
    status = forms.ChoiceField(label="Статус", required=False, choices=[("", "Все статусы"), *ActStatus.choices])
    feature = forms.ChoiceField(label="Особенности", required=False, choices=[("", "Все акты"), *FEATURES.items()])
    q = forms.CharField(label="Поиск", max_length=512, required=False,
                        widget=forms.TextInput(attrs={"placeholder": "№, работа или шифр", "type": "search"}))
    period_group = forms.ChoiceField(label="График", required=False,
                                    choices=[("", "Автоматически"), ("day", "По дням"), ("month", "По месяцам")])

    def __init__(self, data):
        data = data.copy()
        # Старые ссылки передавали дату внутри месяца.
        for key in ("date_from", "date_to"):
            if len(data.get(key, "")) == 10:
                try:
                    data[key] = self.base_fields[key].clean(data[key]).strftime("%Y-%m")
                except forms.ValidationError:
                    pass
        super().__init__(data)
        users = get_user_model().objects.filter(created_acts__isnull=False).only(
            "pk", "first_name", "last_name", "email", "username"
        ).order_by("last_name", "first_name", "pk").distinct()
        self.authors = {user.pk: author_name(user) for user in users}
        duplicates = Counter(self.authors.values())
        for user in users:
            if duplicates[self.authors[user.pk]] > 1:
                self.authors[user.pk] += f" · {user.email or user.username}"
        projects = list(report_projects()[:101])
        self.remote_projects = len(projects) > 100
        if self.remote_projects:
            selected = data.get("project", "")
            projects = (report_projects().filter(pk=int(selected))
                        if selected.isascii() and selected.isdigit() and len(selected) <= 18 else [])
            self.fields["project"].widget.attrs["data-remote"] = "projects"
        self.fields["created_by"].choices = [("", "Все авторы"), ("none", "Без автора"), *self.authors.items()]
        self.fields["project"].choices = [
            ("", "Все проекты"), ("none", "Без проекта"),
            *((pk, project_label(pk, code)) for pk, code in projects),
        ]
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-select" if isinstance(field, forms.ChoiceField) else "form-control"

    def selected(self):
        for field in self:
            value = self.cleaned_data[field.name]
            if not value or field.name == "period_group":
                continue
            if hasattr(field.field, "choices"):
                value = {str(k): v for k, v in field.field.choices}[value]
            elif field.name.startswith("date_"):
                value = value.strftime("%m.%Y")
            elif field.name.startswith("created_") and field.name != "created_by":
                value = value.strftime("%d.%m.%Y")
            yield field.label, value

    def clean(self):
        data = super().clean()
        for start, end in (("date_from", "date_to"), ("created_from", "created_to")):
            if data.get(start) and data.get(end) and data[start] > data[end]:
                self.add_error(end, "Окончание периода раньше начала.")
        return data
