"""将业务异常转换为日常操作提示，不改变 Service 异常契约。"""

from studyos.core import exceptions


def friendly_error(error: exceptions.StudyOSError) -> str:
    """按异常类别显示中文；未知验证信息不泄露内部字段名。"""
    messages = {
        exceptions.CourseNotFoundError: "课程已不存在，请重新选择。",
        exceptions.KnowledgePointNotFoundError: "知识点已不存在，请重新选择。",
        exceptions.ProblemNotFoundError: "题目已不存在，请重新选择。",
        exceptions.MistakeNotFoundError: "错题已不存在，请刷新页面。",
        exceptions.CourseHasDependenciesError: "课程仍有关联学习数据，无法删除。",
        exceptions.KnowledgePointHasDependenciesError: "知识点已关联题目，无法删除。",
        exceptions.ProblemHasDependenciesError: "该题目已关联错题记录，不能直接删除。",
        exceptions.KnowledgePointCourseMismatchError: "知识点不属于当前课程，请重新选择。",
    }
    if isinstance(error, exceptions.AttachmentValidationError):
        return str(error)
    return messages.get(type(error), "填写内容不符合要求，请检查必填项和数值范围。")
