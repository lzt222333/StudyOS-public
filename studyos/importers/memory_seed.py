"""版本化 Learner Memory Seed：本地解析、精确匹配、预览后确认。"""

import json
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError as PydanticValidationError, field_validator

from studyos.core.exceptions import ValidationError
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.memory_service import (
    COURSE_FIELDS, POINT_FIELDS, PROFILE_FIELDS, MemoryService,
)


class SeedBase(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LearnerProfileSeed(SeedBase):
    summary: str | None = Field(default=None, max_length=8000)
    learning_preferences: str | None = Field(default=None, max_length=8000)
    language_preferences: str | None = Field(default=None, max_length=8000)
    teaching_context: str | None = Field(default=None, max_length=8000)
    notes: str | None = Field(default=None, max_length=8000)


class CourseMemorySeed(SeedBase):
    course_name: str = Field(min_length=1)
    summary: str | None = Field(default=None, max_length=8000)
    stable_understandings: str | None = Field(default=None, max_length=8000)
    recurring_confusions: str | None = Field(default=None, max_length=8000)
    effective_explanations: str | None = Field(default=None, max_length=8000)
    open_questions: str | None = Field(default=None, max_length=8000)
    notes: str | None = Field(default=None, max_length=8000)

    @field_validator("course_name")
    @classmethod
    def require_course_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("课程名称不能为空。")
        return value


class KnowledgePointMemorySeed(SeedBase):
    course_name: str = Field(min_length=1)
    knowledge_point_name: str = Field(min_length=1)
    understood: str | None = Field(default=None, max_length=8000)
    confusions: str | None = Field(default=None, max_length=8000)
    effective_explanations: str | None = Field(default=None, max_length=8000)
    open_questions: str | None = Field(default=None, max_length=8000)
    notes: str | None = Field(default=None, max_length=8000)

    @field_validator("course_name", "knowledge_point_name")
    @classmethod
    def require_names(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("匹配名称不能为空。")
        return value


class LearningEpisodeSeed(SeedBase):
    external_id: str = Field(min_length=1, max_length=200)
    course_name: str = Field(min_length=1)
    knowledge_point_name: str | None = None
    occurred_at: datetime
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=1200)
    learner_state: str | None = Field(default=None, max_length=1200)
    effective_explanation: str | None = Field(default=None, max_length=1200)
    unresolved_questions: str | None = Field(default=None, max_length=1200)
    source: str = Field(default="chatgpt_migration", max_length=100)

    @field_validator("external_id", "course_name", "title", "summary", "source")
    @classmethod
    def require_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Seed 必填文本不能为空。")
        return value.strip()


class MemorySeed(SeedBase):
    schema_version: Literal[1]
    learner_profile: LearnerProfileSeed | None = None
    course_memories: list[CourseMemorySeed] = Field(default_factory=list)
    knowledge_point_memories: list[KnowledgePointMemorySeed] = Field(default_factory=list)
    learning_episodes: list[LearningEpisodeSeed] = Field(default_factory=list)


@dataclass(frozen=True)
class PreviewRow:
    key: str
    kind: str
    label: str
    action: Literal["create", "update", "skip", "unresolved"]
    target_id: int | None = None
    course_id: int | None = None
    conflicts: dict[str, tuple[str, str]] = field(default_factory=dict)
    note: str = ""


@dataclass(frozen=True)
class SeedPreview:
    seed: MemorySeed
    rows: list[PreviewRow]

    def count(self, kind: str, action: str | None = None) -> int:
        return sum(row.kind == kind and (action is None or row.action == action)
                   for row in self.rows)


def parse_seed(raw: bytes | str) -> MemorySeed:
    """只接受版本 1 的 JSON；解析阶段不写数据库。"""
    if len(raw) > 2_000_000:
        raise ValidationError("Seed 文件超过 2 MB。")
    try:
        return MemorySeed.model_validate(json.loads(raw))
    except (ValueError, UnicodeDecodeError, PydanticValidationError) as error:
        raise ValidationError("Seed JSON 格式或 schema_version 无效。") from error


def _normalized(value: str) -> str:
    """仅规范空白、Unicode 形式和大小写，不做模糊匹配。"""
    return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()


def _match_course(name: str, courses) -> tuple[object | None, str]:
    matches = [course for course in courses if _normalized(course.name) == _normalized(name)]
    if len(matches) == 1:
        return matches[0], ""
    return None, "未匹配课程" if not matches else "课程名称有多个精确匹配"


def _match_point(name: str, course_id: int, points) -> tuple[object | None, str]:
    matches = [point for point in points if point.course_id == course_id
               and _normalized(point.name) == _normalized(name)]
    if len(matches) == 1:
        return matches[0], ""
    return None, "未匹配知识点" if not matches else "知识点名称有多个精确匹配"


def _text_fields(seed_item: SeedBase, names: tuple[str, ...]) -> dict[str, str | None]:
    return {name: getattr(seed_item, name) for name in names}


def _compare(key: str, kind: str, label: str, incoming: dict[str, str | None],
             existing, *, target_id: int | None = None,
             course_id: int | None = None) -> PreviewRow:
    if existing is None:
        return PreviewRow(key, kind, label, "create", target_id, course_id)
    conflicts = {}
    fills = False
    for name, value in incoming.items():
        if not value or not value.strip():
            continue
        current = getattr(existing, name) or ""
        if current and current != value.strip():
            conflicts[name] = (current, value.strip())
        elif not current:
            fills = True
    return PreviewRow(key, kind, label, "update" if fills else "skip",
                      target_id, course_id, conflicts)


def build_preview(seed: MemorySeed, courses: CourseService,
                  points: KnowledgePointService, memory: MemoryService) -> SeedPreview:
    """匹配仅依据现有 Service，未匹配对象不会被自动创建。"""
    all_courses = courses.list_courses()
    all_points = points.list_knowledge_points()
    rows: list[PreviewRow] = []
    if seed.learner_profile is not None:
        rows.append(_compare("profile", "profile", "学习画像",
            _text_fields(seed.learner_profile, PROFILE_FIELDS), memory.get_learner_profile()))
    for index, item in enumerate(seed.course_memories):
        course, note = _match_course(item.course_name, all_courses)
        key = f"course:{index}"
        if course is None:
            rows.append(PreviewRow(key, "course", item.course_name, "unresolved", note=note))
            continue
        rows.append(_compare(key, "course", item.course_name,
            _text_fields(item, COURSE_FIELDS), memory.get_course_memory(course.id),
            target_id=course.id, course_id=course.id))
    for index, item in enumerate(seed.knowledge_point_memories):
        course, note = _match_course(item.course_name, all_courses)
        key = f"point:{index}"
        if course is None:
            rows.append(PreviewRow(key, "point", item.knowledge_point_name,
                                   "unresolved", note=note))
            continue
        point, note = _match_point(item.knowledge_point_name, course.id, all_points)
        if point is None:
            rows.append(PreviewRow(key, "point", item.knowledge_point_name,
                                   "unresolved", course_id=course.id, note=note))
            continue
        rows.append(_compare(key, "point", item.knowledge_point_name,
            _text_fields(item, POINT_FIELDS), memory.get_knowledge_point_memory(point.id),
            target_id=point.id, course_id=course.id))
    seen_external_ids: set[str] = set()
    for index, item in enumerate(seed.learning_episodes):
        key = f"episode:{index}"
        course, note = _match_course(item.course_name, all_courses)
        if course is None:
            rows.append(PreviewRow(key, "episode", item.title, "unresolved", note=note))
            continue
        if item.external_id in seen_external_ids or memory.get_learning_episode_by_external_id(item.external_id):
            rows.append(PreviewRow(key, "episode", item.title, "skip",
                                   course_id=course.id, note="external_id 已存在"))
            continue
        seen_external_ids.add(item.external_id)
        point_id = None
        if item.knowledge_point_name:
            point, note = _match_point(item.knowledge_point_name, course.id, all_points)
            if note == "知识点名称有多个精确匹配":
                rows.append(PreviewRow(key, "episode", item.title, "unresolved",
                                       course_id=course.id, note=note))
                continue
            point_id = point.id if point is not None else None
        rows.append(PreviewRow(key, "episode", item.title, "create",
                               target_id=point_id, course_id=course.id,
                               note="仅关联课程；知识点未匹配" if item.knowledge_point_name and point_id is None else ""))
    return SeedPreview(seed, rows)


def _chosen_fields(incoming: dict[str, str | None], existing,
                   overrides: dict[str, str | None]) -> dict[str, str | None]:
    """已有非空内容默认保留；冲突只有显式选择才覆盖。"""
    chosen: dict[str, str | None] = {}
    for name, value in incoming.items():
        if name in overrides:
            chosen[name] = overrides[name]
        elif value and value.strip() and (existing is None or not getattr(existing, name)):
            chosen[name] = value
    return chosen


def apply_seed(seed: MemorySeed, courses: CourseService,
               points: KnowledgePointService, memory: MemoryService,
               overrides: dict[str, dict[str, str | None]] | None = None) -> dict[str, int]:
    """仅在确认操作调用；重新匹配当前数据库，所有写入经 MemoryService。"""
    preview = build_preview(seed, courses, points, memory)
    overrides = overrides or {}
    result = {"created": 0, "updated": 0, "skipped": 0, "unresolved": 0}
    for row in preview.rows:
        if row.action == "unresolved":
            result["unresolved"] += 1
            continue
        if row.kind == "episode":
            if row.action == "skip":
                result["skipped"] += 1
                continue
            item = seed.learning_episodes[int(row.key.split(":")[1])]
            memory.create_learning_episode(
                row.course_id, item.title, item.summary,
                knowledge_point_id=row.target_id, occurred_at=item.occurred_at,
                learner_state=item.learner_state,
                effective_explanation=item.effective_explanation,
                unresolved_questions=item.unresolved_questions,
                source=item.source, external_id=item.external_id,
            )
            result["created"] += 1
            continue
        if row.kind == "profile":
            item = seed.learner_profile
            existing = memory.get_learner_profile()
            incoming = _text_fields(item, PROFILE_FIELDS)
            write = lambda fields: memory.upsert_learner_profile(**fields)
        elif row.kind == "course":
            item = seed.course_memories[int(row.key.split(":")[1])]
            existing = memory.get_course_memory(row.target_id)
            incoming = _text_fields(item, COURSE_FIELDS)
            write = lambda fields, identifier=row.target_id: memory.upsert_course_memory(identifier, **fields)
        else:
            item = seed.knowledge_point_memories[int(row.key.split(":")[1])]
            existing = memory.get_knowledge_point_memory(row.target_id)
            incoming = _text_fields(item, POINT_FIELDS)
            write = lambda fields, identifier=row.target_id: memory.upsert_knowledge_point_memory(identifier, **fields)
        chosen = _chosen_fields(incoming, existing, overrides.get(row.key, {}))
        if not chosen:
            result["skipped"] += 1
            continue
        write(chosen)
        result["created" if existing is None else "updated"] += 1
    return result
