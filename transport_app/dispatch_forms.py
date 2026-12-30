from django import forms

from .models import Slinger


def text(label, limit=150, required=False, **attrs):
    return forms.CharField(label=label, max_length=limit, required=required, widget=forms.TextInput(attrs=attrs))


def day(label, required=False):
    return forms.DateField(label=label, required=required, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))


def person(label, required=False):
    return text(label, required=required, list="transport-people")


def decision(label):
    return forms.ChoiceField(label=label, required=False, choices=[("", "Не указано"), ("yes", "Да"), ("no", "Нет")])


class DispatchForm(forms.Form):
    version = forms.IntegerField(widget=forms.HiddenInput, initial=1)
    date = day("Дата заявки", True)
    organization = text("Организация", 200, True)
    contract = text("Номер и дата договора", 200, placeholder="Номер от ДД.ММ.ГГГГ")
    contact = person("Ответственное лицо", True)
    phone = text("Контактный телефон", 40, True)
    site = text("Участок / объект", 100, True)
    place = text("Площадка / адрес подачи", 100)
    author = person("Исполнитель")
    approver = person("Руководитель")
    guard = person("Наличие охраны подтверждает")
    safety = person("Ответственный за безопасное производство работ")
    power = decision("Работа вблизи ЛЭП")
    order = text("Приказ №", 80)
    order_date = day("Дата приказа")
    issuer = text("Кто выдал разрешение", 200)
    voltage = text("Напряжение с единицей измерения", 40)
    permit = text("Разрешение №", 80)
    permit_date = day("Дата разрешения")
    cert = text("Удостоверение ответственного №", 80)
    checked = day("Проверка знаний ответственного")
    ppr = decision("Наличие ППР")
    slinger = text("ФИО стропальщика", list="slinger-options")
    slinger_cert = text("Удостоверение стропальщика №", 80)
    slinger_date = day("Проверка знаний стропальщика")
    remember = forms.BooleanField(label="Сохранить данные стропальщика в моём списке", required=False)
    extra = forms.CharField(label="Другие стропальщики и удостоверения", required=False,
                            max_length=800, widget=forms.Textarea(attrs={"rows": 2}))

    def clean(self):
        data = super().clean()
        if not data.get("slinger") and any(data.get(k) for k in ("remember", "slinger_cert", "slinger_date")):
            self.add_error("slinger", "Укажите ФИО стропальщика.")
        return data


class MachineForm(forms.Form):
    kind = forms.ChoiceField(label="Форма заявки", choices=[("dsm", "ДСМ и автотранспорт"), ("crane", "Грузоподъёмный кран")])
    vehicle = text("Тип техники", 150, True, list="machine-options")
    quantity = forms.IntegerField(label="Количество, шт.", initial=1, min_value=1, max_value=999)
    spec = text("Характеристики", 200)
    start = day("Начало", True)
    end = day("Окончание", True)
    hours = text("Режим работы", 100, True, list="shift-options", placeholder="С 8 до 20")
    work = text("Характер работ", 300, True)
    equipment = text("Дополнительное оборудование", 200)
    route = text("Маршрут, груз и габариты", 500)

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end"):
            span = (data["end"] - data["start"]).days
            if span < 0 or span > 365:
                self.add_error("end", "Проверьте даты. Допустимо от 1 до 366 дней включительно.")
        if data.get("kind") == "crane":
            data["equipment"] = data["route"] = ""
        return data


class SlingerForm(forms.ModelForm):
    class Meta:
        model = Slinger
        fields = ["name", "certificate", "checked"]
        widgets = {"checked": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})}
