"""从表格式 Word 课表中提取课程导入候选项。"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import re
from typing import BinaryIO

from docx import Document


DocxSource = str | Path | BinaryIO | bytes

_SEMESTER_PATTERN = re.compile(
    r"(?P<start>20\d{2})\s*[-—~至]\s*(?P<end>20\d{2})"
    r"\s*(?:学年)?\s*(?P<term>秋|春)"
)
_CANONICAL_SEMESTER_PATTERN = re.compile(
    r"^(?P<year>20\d{2})-(?P<term>fall|spring)$", re.IGNORECASE
)
_COURSE_WITH_SCHEDULE_PATTERN = re.compile(
    r"^(?P<name>.+?)\s+(?P<section>\d{1,3})\s+"
    r"(?P<schedule>\(.*?周\)\s*\(.*?节\).*)$"
)
_COURSE_HEADER_PATTERN = re.compile(
    r"^(?P<name>.+?)\s+(?P<section>\d{1,3})$"
)
_SCHEDULE_PATTERN = re.compile(r"^\(.*?周\)\s*\(.*?节\)")
_PERIOD_END_PATTERN = re.compile(r"\(.*?节\)")
_BRACKET_ONLY_PATTERN = re.compile(r"^[（(].+[）)]$")
_CHINESE_NAME_PATTERN = re.compile(r"^[\u3400-\u9fff·]{2,10}$")
_LOCATION_SUFFIX_PATTERN = re.compile(r"(?:楼|教室|学院|馆|中心|场|校区|区)$")


class TimetableParseError(ValueError):
    """课表文件无法读取或没有识别出课程。"""


@dataclass(frozen=True, slots=True)
class CourseImportCandidate:
    """尚未写入数据库的课程候选项。"""

    name: str
    teacher: str | None = None
    semester: str | None = None
    language: str = "zh"
    raw_text: str | None = None
    section: str | None = None


@dataclass(slots=True)
class _CourseOccurrence:
    """单个课表单元格内识别到的课程记录。"""

    name: str
    teachers: list[str]
    semester: str | None
    language: str
    raw_text: str
    sections: list[str]


def _collapse_whitespace(value: str) -> str:
    """将 Word 中的换行、不间断空格和连续空白统一为单个空格。"""

    return " ".join(value.replace("\xa0", " ").split())


def normalize_course_name(value: str) -> str:
    """清理课程名称，并把独立括号后缀贴回课程名称。"""

    normalized = _collapse_whitespace(value)
    return re.sub(r"\s+([（(])", r"\1", normalized).strip()


def normalize_semester(value: str | None) -> str | None:
    """将学年学期文本转换为 StudyOS 的规范学期标识。"""

    if value is None:
        return None
    normalized = _collapse_whitespace(value)
    if not normalized:
        return None

    canonical_match = _CANONICAL_SEMESTER_PATTERN.fullmatch(normalized)
    if canonical_match:
        term = canonical_match.group("term").capitalize()
        return f"{canonical_match.group('year')}-{term}"

    semester_match = _SEMESTER_PATTERN.search(normalized)
    if not semester_match:
        return None
    if semester_match.group("term") == "秋":
        return f"{semester_match.group('start')}-Fall"
    return f"{semester_match.group('end')}-Spring"


def course_identity_key(name: str, semester: str | None) -> tuple[str, str]:
    """返回用于导入去重的“规范课程名 + 规范学期”键。"""

    normalized_semester = normalize_semester(semester)
    if normalized_semester is None:
        normalized_semester = _collapse_whitespace(semester or "")
    return normalize_course_name(name).casefold(), normalized_semester.casefold()


def _suggest_language(name: str) -> str:
    """只对明确含“俄语”的课程给出安全语言建议。"""

    return "ru" if "俄语" in name else "zh"


def _extract_teacher(schedule_text: str) -> str | None:
    """从周次、节次之后的“地点 + 教师”文本中提取教师。"""

    period_match = _PERIOD_END_PATTERN.search(schedule_text)
    if period_match is None:
        return None
    tail = _collapse_whitespace(schedule_text[period_match.end() :])
    tokens = tail.split()
    if len(tokens) < 2:
        return None

    if len(tokens) >= 3 and tokens[-1].isalpha() and tokens[-2].isalpha():
        return f"{tokens[-2]} {tokens[-1]}"
    final_token = tokens[-1]
    if _CHINESE_NAME_PATTERN.fullmatch(final_token) and not _LOCATION_SUFFIX_PATTERN.search(
        final_token
    ):
        return final_token
    return None


def _append_unique(values: list[str], value: str | None) -> None:
    """按大小写无关方式追加非空且尚未出现的文本。"""

    if value is None:
        return
    normalized = _collapse_whitespace(value)
    if normalized and normalized.casefold() not in {
        existing.casefold() for existing in values
    }:
        values.append(normalized)


def _extract_cell_occurrences(
    cell_text: str, semester: str | None
) -> list[_CourseOccurrence]:
    """按单元格内的课程头和周次行提取课程记录。"""

    lines = [
        _collapse_whitespace(line)
        for line in cell_text.splitlines()
        if _collapse_whitespace(line)
    ]
    occurrences: list[_CourseOccurrence] = []
    current: _CourseOccurrence | None = None

    for index, line in enumerate(lines):
        course_match = _COURSE_WITH_SCHEDULE_PATTERN.match(line)
        if course_match:
            name = normalize_course_name(course_match.group("name"))
            schedule = course_match.group("schedule")
            current = _CourseOccurrence(
                name=name,
                teachers=[],
                semester=semester,
                language=_suggest_language(name),
                raw_text=line,
                sections=[course_match.group("section")],
            )
            _append_unique(current.teachers, _extract_teacher(schedule))
            occurrences.append(current)
            continue

        header_match = _COURSE_HEADER_PATTERN.match(line)
        next_line = lines[index + 1] if index + 1 < len(lines) else ""
        if header_match and _SCHEDULE_PATTERN.match(next_line):
            name_part = header_match.group("name")
            if (
                _BRACKET_ONLY_PATTERN.fullmatch(name_part)
                and index > 0
                and not _SCHEDULE_PATTERN.match(lines[index - 1])
            ):
                name_part = f"{lines[index - 1]} {name_part}"
            name = normalize_course_name(name_part)
            current = _CourseOccurrence(
                name=name,
                teachers=[],
                semester=semester,
                language=_suggest_language(name),
                raw_text=f"{line}\n{next_line}",
                sections=[header_match.group("section")],
            )
            _append_unique(current.teachers, _extract_teacher(next_line))
            occurrences.append(current)
            continue

        if current is not None and _SCHEDULE_PATTERN.match(line):
            _append_unique(current.teachers, _extract_teacher(line))

    return occurrences


def _merge_occurrences(
    occurrences: list[_CourseOccurrence],
) -> list[CourseImportCandidate]:
    """按课程名和学期去重，并稳定合并教师与课序号。"""

    merged: dict[tuple[str, str], _CourseOccurrence] = {}
    for occurrence in occurrences:
        key = course_identity_key(occurrence.name, occurrence.semester)
        existing = merged.get(key)
        if existing is None:
            merged[key] = occurrence
            continue
        for teacher in occurrence.teachers:
            _append_unique(existing.teachers, teacher)
        for section in occurrence.sections:
            _append_unique(existing.sections, section)

    return [
        CourseImportCandidate(
            name=occurrence.name,
            teacher=" / ".join(occurrence.teachers) or None,
            semester=occurrence.semester,
            language=occurrence.language,
            raw_text=occurrence.raw_text,
            section=" / ".join(occurrence.sections) or None,
        )
        for occurrence in merged.values()
    ]


def parse_timetable_docx(source: DocxSource) -> list[CourseImportCandidate]:
    """解析 Word 课表，返回去重后的课程候选项，不访问数据库。"""

    document_source: str | BinaryIO
    if isinstance(source, bytes):
        document_source = BytesIO(source)
    elif isinstance(source, Path):
        document_source = str(source)
    else:
        document_source = source

    try:
        document = Document(document_source)
    except Exception as error:
        raise TimetableParseError("无法读取该 Word 课表，请确认文件是有效的 .docx。") from error

    document_text = "\n".join(
        [paragraph.text for paragraph in document.paragraphs]
        + [cell.text for table in document.tables for row in table.rows for cell in row.cells]
    )
    semester = normalize_semester(document_text)

    occurrences: list[_CourseOccurrence] = []
    seen_cell_texts: set[str] = set()
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                cell_text = cell.text.strip()
                if not cell_text or cell_text in seen_cell_texts:
                    continue
                seen_cell_texts.add(cell_text)
                occurrences.extend(_extract_cell_occurrences(cell_text, semester))

    candidates = _merge_occurrences(occurrences)
    if not candidates:
        raise TimetableParseError(
            "未能从该文件识别课程，请确认文件是学校导出的 Word 课表。"
        )
    return candidates
