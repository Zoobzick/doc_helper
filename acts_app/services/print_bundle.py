"""One duplex job per act. Each copy starts on a new sheet."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PyPDF2 import PdfReader, PdfWriter
from PyPDF2.generic import DictionaryObject, NameObject

from acts_app.models import AttachmentType
from documents_app.utils.pdf_utils import convert_docx_to_pdf
from .act_docx_generator import render_act_docx
from .registry_p3_docx_generator import generate_registry_p3_docx_bytes, render_registry_p8


class MissingDocuments(Exception):
    pass


def append_copies(writer, reader, count):
    pages = list(reader.pages)
    if not pages or count < 1:
        raise ValueError("Empty PDF or invalid copy count")
    for _ in range(count):
        for page in pages:
            writer.add_page(page)
        if len(pages) % 2:
            last = pages[-1]
            box = last.mediabox
            blank = writer.add_blank_page(width=box.width, height=box.height)
            blank.rotate(last.rotation)


def _read_attachment(field, label, missing):
    try:
        with field.open("rb") as source:
            reader = PdfReader(BytesIO(source.read()))
        if not len(reader.pages):
            raise ValueError("Empty PDF")
        return reader
    except Exception:
        # Storage backends and PDF parsers raise different errors for unreadable files.
        missing.append(label)
        return None


def build_print_bundle(act, confirmed_missing=()):
    missing = []
    passports = []
    seen = set()
    for row in act.materials.select_related("passport").order_by("position", "id"):
        if not row.passport_id:
            missing.append(f"Материал {row.position} — {row.manual_name} (ручной ввод)")
        elif row.passport_id not in seen:
            seen.add(row.passport_id)
            label = f"Паспорт {row.position} — {row.passport.document_number or row.passport.original_name}"
            passports.append(_read_attachment(row.passport.file, label, missing))

    items = list(act.approval_items.select_related("approval").order_by("position", "id"))
    approvals = [
        _read_attachment(item.approval.file,
                         f"Согласование {item.position} — {item.label_override or item.approval.description}", missing)
        for item in items
    ]
    if missing and list(confirmed_missing) != missing:
        raise MissingDocuments(missing)

    writer = PdfWriter()
    writer._root_object[NameObject("/ViewerPreferences")] = DictionaryObject({
        NameObject("/Duplex"): NameObject("/DuplexFlipLongEdge"),
    })
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)

        def add_docx(path, copies):
            pdf = convert_docx_to_pdf(path, folder)
            append_copies(writer, PdfReader(BytesIO(pdf.read_bytes())), copies)

        # Rendering rebuilds the appendix and creates/removes the registry records.
        render_act_docx(act).save(folder / "act.docx")
        add_docx(folder / "act.docx", act.copies_count)
        registries = act.attachments.order_by("-created_at", "-id")
        p3 = registries.filter(type=AttachmentType.MATERIALS_REGISTRY).first()
        if p3:
            path = folder / "p3.docx"
            path.write_bytes(generate_registry_p3_docx_bytes(act=act, registry=p3))
            add_docx(path, 2)
        for reader in filter(None, passports):
            append_copies(writer, reader, 1)
        p8 = registries.filter(type=AttachmentType.APPROVALS_REGISTRY).first()
        if p8:
            render_registry_p8(act, p8, items).save(folder / "p8.docx")
            add_docx(folder / "p8.docx", 2)
        for reader in filter(None, approvals):
            append_copies(writer, reader, 1)

    output = BytesIO()
    writer.write(output)
    output.seek(0)
    return output, len(writer.pages) // 2
