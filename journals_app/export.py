from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.page import PageMargins


def journal_xlsx(entries):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "ОЖР"
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "A2"
    sheet.column_dimensions["A"].width = 17
    sheet.column_dimensions["B"].width = 80
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.orientation = sheet.ORIENTATION_PORTRAIT
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.page_margins = PageMargins(left=.4, right=.35, top=.45, bottom=.55, header=.2, footer=.25)
    sheet.print_title_rows = "1:1"
    sheet.oddFooter.left.text = "ОЖР"
    sheet.oddFooter.right.text = "Страница &P из &N"

    center = Alignment(horizontal="center", vertical="center")
    wrapped = Alignment(horizontal="left", vertical="center", wrap_text=True, indent=1)
    sheet.append(["Дата", "Наименование работ"])
    sheet.row_dimensions[1].height = 28
    for cell in sheet[1]:
        cell.font = Font(name="Calibri", size=12, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="243D54")
        cell.alignment = center

    thin = Side(style="thin", color="B4C0CA")
    border = Border(top=thin, left=thin, right=thin, bottom=thin)
    regular = Font(name="Calibri", size=11, color="18232D")
    previous = None
    index = 2
    for day, name in entries:
        if previous is not None and day != previous:
            index += 1
        previous = day
        date_cell = sheet.cell(index, 1, day)
        date_cell.number_format = "dd.mm.yyyy"
        date_cell.alignment = center
        date_cell.font = regular
        work_cell = sheet.cell(index, 2, name)
        # Work descriptions are literal user input, even when starting with '='.
        work_cell.data_type = "s"
        work_cell.font = regular
        work_cell.alignment = wrapped
        for cell in (date_cell, work_cell):
            cell.border = border
        # Leave row height automatic so Excel can wrap long descriptions at print time.
        index += 1

    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return output
