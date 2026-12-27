"""An in-memory document with fictional data only."""
from io import BytesIO

from docx import Document
from studyos.importers.timetable_docx import parse_timetable_docx


def test_synthetic_timetable():
    doc = Document()
    doc.add_paragraph("示例学期 2030-2031 秋")
    table = doc.add_table(rows=2, cols=2)
    table.cell(1, 1).text = "示例课程 01\n(1~3周) (1-2节) 示范楼101 示例甲"
    data = BytesIO()
    doc.save(data)
    courses = parse_timetable_docx(data.getvalue())
    assert [course.name for course in courses] == ["示例课程"]
