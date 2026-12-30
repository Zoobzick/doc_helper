from datetime import date
from pathlib import Path
from zipfile import ZipFile

from django.conf import settings
from lxml import etree

MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()


def formatted(day, numeric=False):
    if not day:
        return "__________"
    d = date.fromisoformat(day)
    month = f"{d.month:02}" if numeric else MONTHS[d.month - 1]
    return f"«{d.day:02}» {month} {d.year} г."


def build_dispatch(request, destination):
    from .services import _replace_tokens

    info = request.dispatch.copy()
    crane = info["kind"] == "crane"
    template = "transport_crane.docx" if crane else "transport_dsm.docx"
    info["number"] = request.pk
    info["site"] = ", ".join(filter(None, [info["site"], info["place"]]))
    info["period"] = f'с {formatted(info["start"], crane)} по {formatted(info["end"], crane)}'
    info["date"] = formatted(info["date"], True)
    for key in ["order_date", "permit_date", "checked"]:
        info[key] = formatted(info.get(key))
    for key in ["power", "ppr"]:
        info[key] = {"yes": "☒ да  ☐ нет", "no": "☐ да  ☒ нет"}.get(info.get(key), "☐ да  ☐ нет")
    if crane:
        line = "{}, удостоверение № {}, дата последней проверки знаний {}".format(
            info.get("slinger") or "________", info.get("slinger_cert") or "____", formatted(info.get("slinger_date")))
        info["slingers"] = "\n".join(filter(None, [line, info.get("extra")]))
    for key in ["contract", "order", "issuer", "voltage", "permit", "cert", "guard", "safety"]:
        info[key] = info.get(key) or "________"
    with ZipFile(Path(settings.BASE_DIR) / "document_templates" / "docx" / template) as source, ZipFile(destination, "w") as output:
        root = etree.fromstring(source.read("word/document.xml"))
        _replace_tokens(root, {"{{" + k + "}}": v for k, v in info.items()})
        for entry in source.infolist():
            content = (etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)
                       if entry.filename == "word/document.xml" else source.read(entry))
            output.writestr(entry, content)
