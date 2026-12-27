"""通过 MemoryService 为现有 AI Context 提供有限的长期学习记忆。"""

from studyos.ai.types import AIContextItem
from studyos.services.memory_service import MemoryService


COURSE_EPISODE_LIMIT = 10
COURSE_POINT_MEMORY_LIMIT = 1
RELEVANT_EPISODE_LIMIT = 5
GLOBAL_MEMORY_CHARS = 1500
COURSE_MEMORY_CHARS = 9000
RELEVANT_MEMORY_CHARS = 5000
FIELD_CHARS = 800


def _memory_item(key: str, label: str, **data: object) -> AIContextItem:
    return AIContextItem(key=key, label=label, data=data, kind="memory")


def _budget(items: list[AIContextItem], limit: int) -> tuple[list[AIContextItem], bool]:
    """按画像、课程、知识点、事件顺序使用有限字符预算。"""
    remaining = limit
    output: list[AIContextItem] = []
    truncated = False
    for item in items:
        if remaining <= 0:
            truncated = True
            break
        data: dict[str, object] = {}
        for field, value in item.data.items():
            if isinstance(value, str):
                clipped = value[:min(FIELD_CHARS, remaining)]
                truncated |= len(clipped) < len(value)
                data[field] = clipped
                remaining -= len(clipped)
            else:
                data[field] = value
        output.append(item.model_copy(update={"data": data}))
    return output, truncated


class MemoryContextBuilder:
    """只组装长期记忆，不读取数据库或调用 AI Provider。"""

    def __init__(self, memory: MemoryService) -> None:
        self.memory = memory

    def _profile(self) -> list[AIContextItem]:
        profile = self.memory.get_learner_profile()
        if profile is None:
            return []
        return [_memory_item("MEMORY:PROFILE", "学习画像",
            summary=profile.summary, learning_preferences=profile.learning_preferences,
            language_preferences=profile.language_preferences,
            teaching_context=profile.teaching_context)]

    def _course(self, course_id: int) -> list[AIContextItem]:
        memory = self.memory.get_course_memory(course_id)
        if memory is None:
            return []
        return [_memory_item(f"MEMORY:COURSE:{course_id}", "课程长期记忆",
            summary=memory.summary, stable_understandings=memory.stable_understandings,
            recurring_confusions=memory.recurring_confusions,
            effective_explanations=memory.effective_explanations,
            open_questions=memory.open_questions, notes=memory.notes)]

    def _point(self, knowledge_point_id: int | None) -> list[AIContextItem]:
        if knowledge_point_id is None:
            return []
        memory = self.memory.get_knowledge_point_memory(knowledge_point_id)
        if memory is None:
            return []
        return [self._point_item(memory)]

    @staticmethod
    def _point_item(memory) -> AIContextItem:
        return _memory_item(f"MEMORY:KP:{memory.knowledge_point_id}", "知识点长期记忆",
            understood=memory.understood, confusions=memory.confusions,
            effective_explanations=memory.effective_explanations,
            open_questions=memory.open_questions, notes=memory.notes)

    @staticmethod
    def _episodes(episodes) -> list[AIContextItem]:
        return [_memory_item(f"EPISODE:{episode.id}", episode.title,
            occurred_at=episode.occurred_at.isoformat(), title=episode.title,
            summary=episode.summary, learner_state=episode.learner_state,
            effective_explanation=episode.effective_explanation,
            unresolved_questions=episode.unresolved_questions,
            source=episode.source) for episode in episodes]

    def global_items(self) -> tuple[list[AIContextItem], bool]:
        return _budget(self._profile(), GLOBAL_MEMORY_CHARS)

    def course_items(self, course_id: int) -> tuple[list[AIContextItem], bool]:
        episodes = self.memory.list_course_episodes(course_id, COURSE_EPISODE_LIMIT + 1)
        point_memories = self.memory.list_course_knowledge_point_memories(
            course_id, COURSE_POINT_MEMORY_LIMIT)
        items = (self._profile() + self._course(course_id)
                 + [self._point_item(memory) for memory in point_memories]
                 + self._episodes(episodes[:COURSE_EPISODE_LIMIT]))
        budgeted, truncated = _budget(items, COURSE_MEMORY_CHARS)
        return budgeted, truncated or len(episodes) > COURSE_EPISODE_LIMIT

    def relevant_items(self, course_id: int, knowledge_point_id: int | None,
                       problem_id: int | None = None, mistake_id: int | None = None
                       ) -> tuple[list[AIContextItem], bool]:
        candidates = []
        if knowledge_point_id is not None:
            candidates += self.memory.list_knowledge_point_episodes(
                knowledge_point_id, RELEVANT_EPISODE_LIMIT + 1)
        if problem_id is not None:
            candidates += self.memory.list_recent_episodes(
                limit=RELEVANT_EPISODE_LIMIT + 1, problem_id=problem_id)
        if mistake_id is not None:
            candidates += self.memory.list_recent_episodes(
                limit=RELEVANT_EPISODE_LIMIT + 1, mistake_id=mistake_id)
        episodes = sorted({item.id: item for item in candidates}.values(),
                          key=lambda item: (item.occurred_at, item.id), reverse=True)
        items = (self._profile() + self._course(course_id) + self._point(knowledge_point_id)
                 + self._episodes(episodes[:RELEVANT_EPISODE_LIMIT]))
        budgeted, truncated = _budget(items, RELEVANT_MEMORY_CHARS)
        return budgeted, truncated or len(episodes) > RELEVANT_EPISODE_LIMIT

    def classroom_items(self, course_id: int, point_ids: list[int],
                        excluded_external_id: str) -> tuple[list[AIContextItem], bool]:
        """课后总结只取本课程少量相关记忆，并排除本节既有总结。"""
        points = []
        for point_id in list(dict.fromkeys(point_ids))[:5]:
            memory = self.memory.get_knowledge_point_memory(point_id)
            if memory is not None:
                points.append(self._point_item(memory))
        episodes = [episode for episode in self.memory.list_course_episodes(course_id, 20)
                    if episode.external_id != excluded_external_id]
        items = self._profile() + self._course(course_id) + points + self._episodes(episodes[:5])
        budgeted, truncated = _budget(items, COURSE_MEMORY_CHARS)
        return budgeted, truncated or len(episodes) > 5 or len(point_ids) > 5
