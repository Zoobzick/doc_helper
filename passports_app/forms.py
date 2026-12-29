from __future__ import annotations

import os
from django import forms

from .models import Passport, Material
from .services import get_physical_sheets_for_uploaded_file
from .parsers import parse_document_date


ALLOWED_FILE_EXTS = {"pdf", "psd", "xlsx", "docx"}
ALLOWED_ARCHIVE_EXTS = {"zip"}


class PassportUploadForm(forms.Form):
    """
    ОДНА форма для:
    - одиночного файла паспорта (pdf/psd/xlsx/docx)
    - архива (zip)
    """
    file = forms.FileField(label="Файл (паспорт или ZIP архив)", required=True)

    # поля для одиночного файла (при zip игнорируются)
    material = forms.CharField(
        label="Материал",
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Напр.: Труба 45х3"}),
    )
    document_name = forms.CharField(
        label="Наименование документа",
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Напр.: сертификат качества и количества"}),
    )
    document_number = forms.CharField(
        label="Номер документа",
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Напр.: 1710087457"}),
    )
    document_date = forms.DateField(
        label="Дата документа",
        required=False,
        input_formats=["%Y-%m-%d", "%d.%m.%Y"],
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )

    document_date_text = forms.CharField(
        label="Дата как в документе", required=False, max_length=32,
        help_text="Если заполнено, используется вместо полной даты. Полную дату можно оставить пустой.",
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Например: 07.2026г. или Июль 2026 года"}),
    )

    # поведение кнопок (только для одиночного файла)
    action = forms.CharField(required=False, widget=forms.HiddenInput())

    def clean_file(self):
        if hasattr(self.files, "getlist") and len(self.files.getlist(self.add_prefix("file"))) > 1:
            raise forms.ValidationError("Выберите один файл или упакуйте несколько паспортов в ZIP.")
        f = self.cleaned_data["file"]
        ext = os.path.splitext(f.name)[1].lower().lstrip(".")
        if ext not in (ALLOWED_FILE_EXTS | ALLOWED_ARCHIVE_EXTS):
            raise forms.ValidationError(
                "Неподдерживаемый формат. Разрешено: "
                + ", ".join(sorted(ALLOWED_FILE_EXTS | ALLOWED_ARCHIVE_EXTS))
            )
        return f


class PassportUpdateForm(forms.ModelForm):
    """
    Редактирование паспорта на странице деталей:
    - материал редактируем строкой (material_name), а в save() привязываем/создаём Material.
    """
    material_name = forms.CharField(
        label="Материал",
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Напр.: Труба 45х3"}),
    )
    replacement_file = forms.FileField(
        label="Новый файл паспорта",
        required=False,
        widget=forms.ClearableFileInput(attrs={"class": "form-control"}),
    )

    class Meta:
        model = Passport
        fields = ("document_name", "document_number", "document_date", "document_date_text", "sheets_count")
        widgets = {
            "document_date_text": forms.TextInput(attrs={"class": "form-control", "placeholder": "Например: 07.2026г. или Июль 2026 года"}),
            "document_name": forms.TextInput(attrs={"class": "form-control"}),
            "document_number": forms.TextInput(attrs={"class": "form-control"}),
            "sheets_count": forms.NumberInput(attrs={"class": "form-control", "min": "1"}),

            # ✅ FIX: нужен format для <input type="date">
            "document_date": forms.DateInput(
                format="%Y-%m-%d",
                attrs={"class": "form-control", "type": "date"},
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["document_date"].input_formats = ["%Y-%m-%d", "%d.%m.%Y"]

        # (passport_instance) текущий объект, чтобы заполнить material_name из FK material
        passport_instance: Passport | None = kwargs.get("instance")
        if passport_instance and passport_instance.material_id:
            self.fields["material_name"].initial = passport_instance.material.name
        self.fields["sheets_count"].label = "Листов (2-ронняя печать)"

    def clean_replacement_file(self):
        f = self.cleaned_data.get("replacement_file")
        if not f:
            return f

        ext = os.path.splitext(f.name)[1].lower().lstrip(".")
        if ext not in ALLOWED_FILE_EXTS:
            raise forms.ValidationError(
                "Неподдерживаемый формат. Разрешено: "
                + ", ".join(sorted(ALLOWED_FILE_EXTS))
            )
        return f

    def save(self, commit: bool = True) -> Passport:
        passport: Passport = super().save(commit=False)

        # (material_name) строка от пользователя
        material_name = (self.cleaned_data.get("material_name") or "").strip()
        if material_name:
            material, _ = Material.objects.get_or_create(name=material_name)
            passport.material = material
        else:
            passport.material = None

        # (needs_review) можно простое правило: если не все ключевые поля заполнены — требует проверки
        passport.needs_review = not bool(
            passport.material_id and passport.document_name and passport.document_number
            and (passport.document_date_text or passport.document_date)
        )
        if passport.document_date_text and parse_document_date(passport.document_date_text)[2]:
            passport.needs_review = True

        replacement_file = self.cleaned_data.get("replacement_file")
        if replacement_file:
            passport.file = replacement_file
            passport.original_name = os.path.basename(replacement_file.name)
            passport.file_ext = os.path.splitext(replacement_file.name)[1].lower().lstrip(".")[:10]
            if "sheets_count" not in self.changed_data:
                passport.sheets_count = get_physical_sheets_for_uploaded_file(replacement_file, passport.file_ext)

        if commit:
            passport.save()

        return passport
