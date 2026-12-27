"""只经现有 Service 构建有限的学习上下文。"""

from studyos.ai.types import AIContextItem, AIContextPack, AIImage
from studyos.ai.memory_context import MemoryContextBuilder
from studyos.core.exceptions import CourseNotFoundError, MistakeNotFoundError, ProblemNotFoundError
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.memory_service import MemoryService
from studyos.services.problem_service import ProblemService


COURSE_POINTS_LIMIT = 100
COURSE_PROBLEMS_LIMIT = 30
COURSE_MISTAKES_LIMIT = 30
GLOBAL_RECENT_LIMIT = 20
RELATED_MISTAKES_LIMIT = 5
IMAGE_LIMIT = 4
PHOTO_POINTS_LIMIT = 20
PHOTO_GLOBAL_COURSES_LIMIT = 20
TEXT_LIMIT = 4000
CLASSROOM_EVENT_CHARS = 20000
CLASSROOM_FACT_CHARS = 6000
CLASSROOM_RECENT_ANSWERS = 30


def _text(value: str | None, limit: int = TEXT_LIMIT) -> str | None:
    return value[:limit] if value is not None else None


def _item(prefix: str, identifier: int, label: str, **data: object) -> AIContextItem:
    return AIContextItem(key=f"{prefix}:{identifier}", label=label, data=data)


def _recent(items: list, limit: int) -> tuple[list, bool]:
    ordered = sorted(items, key=lambda item: (item.created_at, item.id), reverse=True)
    return ordered[:limit], len(ordered) > limit


class ContextBuilder:
    """封装上下文预算、证据标签与只读图片加载。"""

    def __init__(self, courses: CourseService, points: KnowledgePointService,
                 problems: ProblemService, mistakes: MistakeService,
                 memory: MemoryService | None = None) -> None:
        self.courses = courses
        self.points = points
        self.problems = problems
        self.mistakes = mistakes
        self.memory = MemoryContextBuilder(memory or MemoryService(courses._session_factory))

    def _images(self, problem) -> tuple[list[AIImage], int]:
        attachments = problem.attachments
        images: list[AIImage] = []
        for attachment in attachments[:IMAGE_LIMIT]:
            path = self.problems.storage.resolve(attachment.file_path)
            if path.is_file():
                images.append(AIImage(filename=attachment.original_filename,
                                      mime_type=attachment.mime_type, data=path.read_bytes()))
        return images, len(attachments)

    def build_global_context(self) -> AIContextPack:
        memory_items, memory_truncated = self.memory.global_items()
        courses = self.courses.list_courses()
        problems = self.problems.list_problems()
        mistakes = self.mistakes.list_mistakes(resolved=False)
        points = self.points.list_knowledge_points()
        items = list(memory_items)
        for course in courses:
            items.append(_item("COURSE", course.id, course.name, name=course.name,
                               semester=course.semester, language=course.language,
                               knowledge_point_count=sum(p.course_id == course.id for p in points),
                               problem_count=sum(p.course_id == course.id for p in problems),
                               unresolved_mistake_count=sum(m.problem.course_id == course.id for m in mistakes)))
        recent_problems, truncated_problems = _recent(problems, GLOBAL_RECENT_LIMIT)
        recent_mistakes, truncated_mistakes = _recent(mistakes, GLOBAL_RECENT_LIMIT)
        items += [self._problem_summary(problem) for problem in recent_problems]
        items += [self._mistake_summary(mistake) for mistake in recent_mistakes]
        return AIContextPack(scope="global", items=items,
                             truncated=memory_truncated or truncated_problems or truncated_mistakes)

    def build_course_context(self, course_id: int) -> AIContextPack:
        course = self.courses.get_course(course_id)
        if course is None:
            raise CourseNotFoundError(course_id)
        points = self.points.list_knowledge_points(course_id=course_id)
        problems = self.problems.list_problems(course_id=course_id)
        mistakes = self.mistakes.list_mistakes(course_id=course_id, resolved=False)
        limited_problems, truncated_problems = _recent(problems, COURSE_PROBLEMS_LIMIT)
        limited_mistakes, truncated_mistakes = _recent(mistakes, COURSE_MISTAKES_LIMIT)
        memory_items, memory_truncated = self.memory.course_items(course_id)
        items = memory_items + [_item("COURSE", course.id, course.name, name=course.name,
                       semester=course.semester, language=course.language)]
        items += [_item("KP", point.id, point.name, name=point.name,
                        chapter=point.chapter, importance=point.importance,
                        mastery=point.mastery,
                        last_review=point.last_review.isoformat() if point.last_review else None)
                  for point in points[:COURSE_POINTS_LIMIT]]
        items += [self._problem_summary(problem) for problem in limited_problems]
        items += [self._mistake_summary(mistake) for mistake in limited_mistakes]
        return AIContextPack(scope=f"course:{course_id}", items=items,
                             truncated=(memory_truncated or len(points) > COURSE_POINTS_LIMIT
                                        or truncated_problems or truncated_mistakes))

    def build_photo_context(self, course_id: int | None) -> AIContextPack:
        """课堂图片只附有限课程事实与长期记忆，不加载整批题目错题。"""
        if course_id is None:
            memory_items, memory_truncated = self.memory.global_items()
            courses = self.courses.list_courses()
            items = memory_items + [_item("COURSE", course.id, course.name,
                      name=course.name, semester=course.semester, language=course.language)
                      for course in courses[:PHOTO_GLOBAL_COURSES_LIMIT]]
            return AIContextPack(scope="global", items=items,
                                 truncated=memory_truncated
                                 or len(courses) > PHOTO_GLOBAL_COURSES_LIMIT)
        course = self.courses.get_course(course_id)
        if course is None:
            raise CourseNotFoundError(course_id)
        memory_items, memory_truncated = self.memory.course_items(course_id)
        points = self.points.list_knowledge_points(course_id=course_id)
        items = memory_items + [_item("COURSE", course.id, course.name, name=course.name,
                         semester=course.semester, language=course.language)]
        items += [_item("KP", point.id, point.name, name=point.name,
                        chapter=point.chapter, importance=point.importance)
                  for point in points[:PHOTO_POINTS_LIMIT]]
        return AIContextPack(scope=f"course:{course_id}", items=items,
                             truncated=memory_truncated or len(points) > PHOTO_POINTS_LIMIT)

    def build_classroom_context(self, classroom) -> AIContextPack:
        """仅从当前课堂事件及其引用对象组装有限总结上下文。"""
        course = self.courses.get_course(classroom.course_id)
        if course is None:
            raise CourseNotFoundError(classroom.course_id)
        point_ids = [item["knowledge_point_id"] for item in classroom.events
                     if item["type"] == "knowledge_point_created"]
        for item in classroom.events:
            if item["type"] == "problem_created":
                problem = self.problems.get_problem(item["problem_id"])
                if problem is not None and problem.knowledge_point_id is not None:
                    point_ids.append(problem.knowledge_point_id)
        memory_items, memory_truncated = self.memory.classroom_items(
            classroom.course_id, point_ids, f"class-session-summary:{classroom.id}")
        items = memory_items + [
            AIContextItem(key=f"SESSION:{classroom.id}", label="本节课堂", data={
                "course_id": classroom.course_id,
                "started_at": classroom.started_at.isoformat(),
                "ended_at": classroom.ended_at.isoformat() if classroom.ended_at else None,
                "duration_minutes": classroom.duration_minutes,
            }),
            _item("COURSE", course.id, course.name, name=course.name,
                  semester=course.semester, language=course.language),
        ]
        truncated = memory_truncated
        remaining = CLASSROOM_EVENT_CHARS
        ai_events = [item for item in classroom.events if item["type"] == "ai_question"]
        recent_ids = {item["id"] for item in ai_events[-CLASSROOM_RECENT_ANSWERS:]}
        event_items = []
        for event in reversed(classroom.events):
            key = f"EVENT:{classroom.id}:{event['id']}"
            data = {"event_type": event["type"], "occurred_at": event["occurred_at"]}
            if event["type"] == "ai_question":
                data["question_text"] = event["question_text"]
                data["image_count"] = event.get("image_count", 0)
                answer = event.get("answer_text")
                if answer and event["id"] in recent_ids:
                    data["answer_text"] = answer[:300]
                    truncated |= len(answer) > 300
                truncated |= bool(event.get("truncated"))
                label = event["question_text"][:60]
            else:
                label = event["type"]
                for field in ("problem_id", "mistake_id", "knowledge_point_id"):
                    if field in event:
                        data[field] = event[field]
            cost = sum(len(str(value)) for value in data.values())
            if cost > remaining:
                truncated = True
                continue
            remaining -= cost
            event_items.append(AIContextItem(key=key, label=label, data=data))
        items += list(reversed(event_items))
        fact_remaining = CLASSROOM_FACT_CHARS
        seen_fact_keys: set[str] = set()
        for event in classroom.events:
            fact = None
            if event["type"] == "problem_created":
                problem = self.problems.get_problem(event["problem_id"])
                if problem is not None and problem.course_id == classroom.course_id:
                    fact = _item("PROBLEM", problem.id, problem.question[:80],
                        question=_text(problem.question, 500),
                        answer=_text(problem.answer, 500), chapter=problem.chapter)
                    truncated |= len(problem.question) > 500 or bool(
                        problem.answer and len(problem.answer) > 500)
            elif event["type"] == "mistake_created":
                mistake = self.mistakes.get_mistake(event["mistake_id"])
                if mistake is not None and mistake.problem.course_id == classroom.course_id:
                    fact = _item("MISTAKE", mistake.id, "本节新增错题",
                        problem_id=mistake.problem_id,
                        my_answer=_text(mistake.my_answer, 300),
                        mistake_reason=_text(mistake.mistake_reason, 300))
                    truncated |= bool(mistake.my_answer and len(mistake.my_answer) > 300)
                    truncated |= bool(mistake.mistake_reason and len(mistake.mistake_reason) > 300)
            elif event["type"] == "knowledge_point_created":
                point = self.points.get_knowledge_point(event["knowledge_point_id"])
                if point is not None and point.course_id == classroom.course_id:
                    fact = _item("KP", point.id, point.name,
                        name=point.name, chapter=point.chapter)
            if fact is None or fact.key in seen_fact_keys:
                continue
            seen_fact_keys.add(fact.key)
            cost = len(fact.label) + sum(len(str(value)) for value in fact.data.values())
            if cost > fact_remaining:
                truncated = True
                continue
            fact_remaining -= cost
            items.append(fact)
        return AIContextPack(scope=f"study_session:{classroom.id}", items=items,
                             truncated=truncated)

    def build_problem_context(self, problem_id: int) -> AIContextPack:
        problem = self.problems.get_problem(problem_id)
        if problem is None:
            raise ProblemNotFoundError(problem_id)
        course = problem.course
        memory_items, memory_truncated = self.memory.relevant_items(
            course.id, problem.knowledge_point_id, problem_id=problem.id)
        items = memory_items + [_item("COURSE", course.id, course.name, name=course.name,
                       semester=course.semester, language=course.language),
                 _item("PROBLEM", problem.id, problem.question[:80],
                       question=_text(problem.question), answer=_text(problem.answer),
                       chapter=problem.chapter, difficulty=problem.difficulty,
                       knowledge_point_id=problem.knowledge_point_id)]
        points = self.points.list_knowledge_points(course_id=course.id)
        items += [_item("KP", point.id, point.name, name=point.name,
                        chapter=point.chapter, description=_text(point.description, 1000),
                        importance=point.importance) for point in points[:COURSE_POINTS_LIMIT]]
        related_mistakes, mistakes_truncated = _recent(
            self.mistakes.list_mistakes(problem_id=problem.id, resolved=False),
            RELATED_MISTAKES_LIMIT)
        items += [self._mistake_summary(mistake) for mistake in related_mistakes]
        images, count = self._images(problem)
        return AIContextPack(scope=f"problem:{problem_id}", items=items,
                             images=images, attachment_count=count,
                             truncated=(memory_truncated or mistakes_truncated
                                        or len(points) > COURSE_POINTS_LIMIT or count > IMAGE_LIMIT
                                        or len(images) < min(count, IMAGE_LIMIT)
                                        or len(problem.question) > TEXT_LIMIT
                                        or bool(problem.answer and len(problem.answer) > TEXT_LIMIT)))

    def build_mistake_context(self, mistake_id: int) -> AIContextPack:
        mistake = self.mistakes.get_mistake(mistake_id)
        if mistake is None:
            raise MistakeNotFoundError(mistake_id)
        problem = mistake.problem
        course = problem.course
        memory_items, memory_truncated = self.memory.relevant_items(
            course.id, problem.knowledge_point_id,
            problem_id=problem.id, mistake_id=mistake.id)
        items = memory_items + [_item("COURSE", course.id, course.name, name=course.name,
                       semester=course.semester, language=course.language),
                 _item("PROBLEM", problem.id, problem.question[:80],
                       question=_text(problem.question), answer=_text(problem.answer),
                       chapter=problem.chapter, difficulty=problem.difficulty),
                 _item("MISTAKE", mistake.id, f"错题：{problem.question[:60]}",
                       my_answer=_text(mistake.my_answer), correct_answer=_text(mistake.correct_answer),
                       mistake_type=mistake.mistake_type, mistake_reason=_text(mistake.mistake_reason),
                       review_count=mistake.review_count)]
        if problem.knowledge_point_id:
            point = self.points.get_knowledge_point(problem.knowledge_point_id)
            if point is not None:
                items.append(_item("KP", point.id, point.name, name=point.name,
                                   chapter=point.chapter, description=_text(point.description, 1000)))
            related = [m for m in self.mistakes.list_mistakes(
                knowledge_point_id=problem.knowledge_point_id, resolved=False)
                if m.id != mistake.id]
            limited, related_truncated = _recent(related, RELATED_MISTAKES_LIMIT)
            items += [self._mistake_summary(other) for other in limited]
        else:
            related_truncated = False
        images, count = self._images(problem)
        return AIContextPack(scope=f"mistake:{mistake_id}", items=items, images=images,
                             attachment_count=count,
                             truncated=(memory_truncated or related_truncated or count > IMAGE_LIMIT
                                        or len(images) < min(count, IMAGE_LIMIT)
                                        or any(len(value or "") > TEXT_LIMIT for value in (
                                            problem.question, problem.answer, mistake.my_answer,
                                            mistake.correct_answer, mistake.mistake_reason))))

    @staticmethod
    def _problem_summary(problem) -> AIContextItem:
        return _item("PROBLEM", problem.id, problem.question[:80],
                     course_id=problem.course_id, question_preview=_text(problem.question, 300),
                     chapter=problem.chapter, difficulty=problem.difficulty,
                     knowledge_point_id=problem.knowledge_point_id,
                     created_at=problem.created_at.isoformat())

    @staticmethod
    def _mistake_summary(mistake) -> AIContextItem:
        return _item("MISTAKE", mistake.id, f"错题：{mistake.problem.question[:60]}",
                     problem_id=mistake.problem_id, course_id=mistake.problem.course_id,
                     problem_preview=_text(mistake.problem.question, 200),
                     mistake_type=mistake.mistake_type, review_count=mistake.review_count,
                     created_at=mistake.created_at.isoformat())
