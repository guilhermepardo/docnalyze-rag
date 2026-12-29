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
