"""StudyOS 外部资料解析器。"""

from studyos.importers.timetable_docx import (
    CourseImportCandidate,
    TimetableParseError,
    normalize_course_name,
    normalize_semester,
    parse_timetable_docx,
)

__all__ = [
    "CourseImportCandidate",
    "TimetableParseError",
    "normalize_course_name",
    "normalize_semester",
    "parse_timetable_docx",
]
