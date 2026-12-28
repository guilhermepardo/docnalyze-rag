from io import BytesIO

from reportlab.pdfgen.canvas import Canvas


def pdf(*pages: str, password: str | None = None) -> bytes:
    """A PDF with one page per text, one line per line."""
    file = BytesIO()
    canvas = Canvas(file, encrypt=password)
    for page in pages:
        text = canvas.beginText(40, 800)
        text.textLines(page)
        canvas.drawText(text)
        canvas.showPage()
    canvas.save()

    return file.getvalue()
