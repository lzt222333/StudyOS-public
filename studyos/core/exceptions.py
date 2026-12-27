"""StudyOS 当前业务功能需要的异常。"""


class StudyOSError(Exception):
    """StudyOS 可向用户说明的业务异常基类。"""


class ValidationError(StudyOSError):
    """输入不符合业务规则。"""


class AttachmentValidationError(ValidationError):
    """可在界面上直接说明具体文件的附件验证错误。"""


class CourseNotFoundError(StudyOSError):
    """课程不存在。"""

    def __init__(self, course_id: int) -> None:
        super().__init__(f"Course {course_id} not found.")


class CourseHasDependenciesError(StudyOSError):
    """课程仍有关联学习数据，不能删除。"""

    def __init__(self) -> None:
        super().__init__("Cannot delete course because related study data exists.")


class KnowledgePointNotFoundError(StudyOSError):
    """知识点不存在。"""

    def __init__(self, knowledge_point_id: int) -> None:
        super().__init__(f"Knowledge point {knowledge_point_id} not found.")


class KnowledgePointHasDependenciesError(StudyOSError):
    """知识点已被题目引用，不能删除。"""

    def __init__(self) -> None:
        super().__init__("Cannot delete knowledge point because related problems exist.")


class ProblemNotFoundError(StudyOSError):
    """题目不存在。"""

    def __init__(self, problem_id: int) -> None:
        super().__init__(f"Problem {problem_id} not found.")


class ProblemHasDependenciesError(StudyOSError):
    """题目已被错题记录引用，不能删除。"""

    def __init__(self) -> None:
        super().__init__(
            "Cannot delete problem because related mistake records exist."
        )


class MistakeNotFoundError(StudyOSError):
    """错题记录不存在。"""

    def __init__(self, mistake_id: int) -> None:
        super().__init__(f"Mistake {mistake_id} not found.")


class KnowledgePointCourseMismatchError(StudyOSError):
    """知识点与题目所属课程不一致。"""

    def __init__(self) -> None:
        super().__init__("Knowledge point does not belong to the selected course.")
