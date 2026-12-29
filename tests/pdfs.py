from io import BytesIO

from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Table

FILLER = "The tenant and the landlord agree on the terms of this section, which apply for as long as the lease lasts. "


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


def lease() -> bytes:
    """A document with two levels of headings, a list, and a table on its second page."""
    styles = getSampleStyleSheet()
    file = BytesIO()
    SimpleDocTemplate(file).build(
        [
            Paragraph("1 Property", styles["Heading1"]),
            Paragraph("The apartment is in São Paulo. " + FILLER * 3, styles["BodyText"]),
            Paragraph("1.1 Furniture", styles["Heading2"]),
            Paragraph("These items stay in the apartment. " + FILLER * 3, styles["BodyText"]),
            PageBreak(),
            Paragraph("2 Payments", styles["Heading1"]),
            Paragraph("The rent is due on day five. " + FILLER * 3, styles["BodyText"]),
            Table(
                [["Month", "Rent", "Fee"], ["January", "1,000", "50"], ["February", "1,100", "55"]],
                colWidths=120,
                style=[("GRID", (0, 0), (-1, -1), 0.5, "black"), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")],
            ),
            Paragraph(FILLER * 3, styles["BodyText"]),
        ]
    )

    return file.getvalue()


def form() -> bytes:
    """A filled form: text fields, checkboxes, a table with checkboxes, and a formula."""
    file = BytesIO()
    canvas = Canvas(file)

    def write(y: int, text: str, x: int = 60, font: str = "Helvetica", size: int = 11) -> None:
        canvas.setFont(font, size)
        canvas.drawString(x, y, text)

    write(780, "1 Tenant details", font="Helvetica-Bold", size=16)
    write(750, "The tenant fills in this section before the lease is signed by both parties.")
    write(725, "Full name:")
    canvas.acroForm.textfield(name="name", x=130, y=718, width=200, height=20, value="Ana Souza")
    for y, text, ticked in [(690, "The tenant has pets", True), (665, "The tenant smokes", False)]:
        canvas.acroForm.checkbox(name=text, x=60, y=y - 3, size=14, checked=ticked)
        write(y, text, x=82)
    rows = [("Room", "Condition", "Approved"), ("Kitchen", "Good", True), ("Bathroom", "Damaged", False)]
    for number, row in enumerate(rows):
        y = 610 - number * 28
        for column, value in enumerate(row):
            x = 60 + column * 150
            canvas.rect(x, y, 150, 28)
            if isinstance(value, bool):
                canvas.acroForm.checkbox(name=f"approved {number}", x=x + 60, y=y + 7, size=14, checked=value)
            else:
                write(y + 10, value, x=x + 8)
    write(500, "2 Interest", font="Helvetica-Bold", size=16)
    write(475, "Interest on late payments is calculated with the following formula, for each day of delay:")
    write(440, "I = P × r × t / 365", x=230, font="Times-Italic", size=14)
    write(440, "(1)", x=500)
    write(410, "where P is the amount due, r is the yearly rate and t is the number of days of delay.")
    canvas.showPage()
    canvas.save()

    return file.getvalue()
