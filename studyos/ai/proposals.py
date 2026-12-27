"""可审阅的 AI 建议及本地写入校验。"""

from pydantic import BaseModel, Field

from studyos.core.exceptions import ValidationError
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService


class NewKnowledgePointProposal(BaseModel):
    name: str
    chapter: str | None
    description: str | None
    importance: int


class ProblemOrganizationProposal(BaseModel):
    summary: str | None
    suggested_chapter: str | None
    suggested_difficulty: int | None
    suggested_primary_knowledge_point_id: int | None
    suggested_new_primary_knowledge_point: NewKnowledgePointProposal | None
    related_concepts: list[str]
    rationale: list[str]
    uncertainties: list[str]


class MistakeDiagnosisProposal(BaseModel):
    diagnosis: str
    suggested_mistake_type: str | None
    suggested_mistake_reason: str | None
    related_concepts: list[str]
    next_steps: list[str]
    evidence_keys: list[str]
    uncertainties: list[str]


def apply_problem_proposal(
    problem_id: int, problem_service: ProblemService, point_service: KnowledgePointService,
    *, chapter: str | None = None, difficulty: int | None = None,
    knowledge_point_id: int | None = None,
    new_point: NewKnowledgePointProposal | None = None,
    use_chapter: bool = False, use_difficulty: bool = False, use_point: bool = False,
) -> None:
    """确认后再核对题目、课程和字段，只调用现有 Service。"""
    problem = problem_service.get_problem(problem_id)
    if problem is None:
        raise ValidationError("题目已不存在。")
    updates: dict[str, object] = {}
    if use_chapter:
        updates["chapter"] = chapter
    if use_difficulty:
        if type(difficulty) is not int or not 1 <= difficulty <= 5:
            raise ValidationError("建议难度必须为 1～5。")
        updates["difficulty"] = difficulty
    if use_point:
        if new_point is not None:
            if not new_point.name.strip() or not 1 <= new_point.importance <= 5:
                raise ValidationError("新知识点内容无效。")
            problem_service.create_and_assign_knowledge_point(
                problem_id, name=new_point.name, point_chapter=new_point.chapter,
                description=new_point.description, importance=new_point.importance,
                use_chapter=use_chapter, problem_chapter=chapter,
                difficulty=difficulty if use_difficulty else None,
            )
            return
        else:
            point = point_service.get_knowledge_point(knowledge_point_id) if knowledge_point_id else None
            if point is None or point.course_id != problem.course_id:
                raise ValidationError("建议知识点不属于当前课程。")
            updates["knowledge_point_id"] = point.id
    if not updates:
        raise ValidationError("请至少选择一项建议。")
    problem_service.update_problem(problem_id, **updates)


def apply_mistake_proposal(
    mistake_id: int, mistake_service: MistakeService, *,
    mistake_type: str | None = None, mistake_reason: str | None = None,
    use_type: bool = False, use_reason: bool = False,
) -> None:
    """只允许确认修改错误类型和原因。"""
    if mistake_service.get_mistake(mistake_id) is None:
        raise ValidationError("错题已不存在。")
    updates: dict[str, object] = {}
    if use_type:
        updates["mistake_type"] = mistake_type
    if use_reason:
        updates["mistake_reason"] = mistake_reason
    if not updates:
        raise ValidationError("请至少选择一项建议。")
    mistake_service.update_mistake(mistake_id, **updates)
