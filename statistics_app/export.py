from tempfile import SpooledTemporaryFile

from django.http import FileResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .report import report_records


def append(sheet, values, header=False):
    cells = []
    for value in values:
        if isinstance(value, str):
            value = ILLEGAL_CHARACTERS_RE.sub("", value)
        cell = WriteOnlyCell(sheet, value=value)
        if isinstance(value, str):
            cell.data_type = "s"  # Номера и названия из документов всегда остаются текстом.
        if header:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="143D65")
        cells.append(cell)
    sheet.append(cells)


def table(book, title, labels, widths):
    sheet = book.create_sheet(title)
    sheet.freeze_panes = "A2"
    for column, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    append(sheet, labels, header=True)
    return sheet


def export_report(report, form):
    book = Workbook(write_only=True)
    sheet = table(book, "Сводка", ["DocHelper · АОСР", "Значение"], [42, 64])
    append(sheet, ["Сформировано", timezone.localtime().replace(tzinfo=None)])
    for label, value in form.selected():
        append(sheet, [label, value])
    append(sheet, ["Группировка по дате создания", report["group_label"]])
    totals = report["totals"]
    append(sheet, ["Актов", totals["total"]])
    append(sheet, ["Листов приложений", totals["sheets"]])
    for _, label, count in report["statuses"] + report["features"]:
        append(sheet, [label, count])
    if report["previous"]:
        previous = report["previous"]
        append(sheet, ["Предыдущий период", f"{previous['start']:%d.%m.%Y} — {previous['end']:%d.%m.%Y}"])
        append(sheet, ["Актов ранее", previous["total"]])
        append(sheet, ["Листов ранее", previous["sheets"]])
    append(sheet, ["Проекты", "Один акт может относиться к нескольким проектам."])
    for key, title, label in [
        ("authors", "Авторы", "Автор"), ("projects", "Проекты", "Шифр"), ("work_months", "Месяцы работ", "Месяц"),
    ]:
        sheet = table(book, title, [label, "Актов", "Черновики", "Созданы", "Финальные", "Листы приложений"],
                      [42, 14, 16, 16, 16, 24])
        for item in report[key]:
            append(sheet, [item[k] for k in ("label", "total", "draft", "ready", "final", "sheets")])
    authors = report["authors"]
    sheet = table(book, "Динамика", [
        "Созданы с", "Созданы по", "Актов", "Листы приложений", *[row["label"] for row in authors],
    ], [18, 18, 14, 24] + [26] * len(authors))
    sheet.freeze_panes = "E2"
    for item in report["periods"]:
        append(sheet, [item["start"], item["end"], item["total"], item["sheets"],
                       *[item["counts"].get(row["key"], 0) for row in authors]])
    sheet = table(book, "Акты", ["№", "Дата акта", "Месяц работ", "Создан", "Автор", "Проекты", "Статус",
                                "Листы приложений", "Работы"], [25, 16, 16, 23, 35, 44, 18, 22, 75])
    acts = report_records(report["acts"])
    for act in acts.iterator(chunk_size=500):
        append(sheet, [
            act.number, act.act_date, f"{act.act_month:02d}.{act.act_year}",
            timezone.localtime(act.created_at).replace(tzinfo=None), form.authors.get(act.created_by_id, "Без автора"),
            ", ".join(p.full_code for p in act.projects.all()), act.get_status_display(), act.sheets_total, act.work_name,
        ])
    sheet.auto_filter.ref = f"A1:I{totals['total'] + 1}"
    output = SpooledTemporaryFile(max_size=4 * 1024 * 1024, mode="w+b")
    book.save(output)
    output.seek(0)
    return FileResponse(output, as_attachment=True, filename=f"DocHelper-AOSR-{timezone.localdate()}.xlsx")
