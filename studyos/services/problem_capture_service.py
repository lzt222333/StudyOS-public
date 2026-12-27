"""快速录题时协调题目和原图的创建。"""

from pathlib import PurePath
from datetime import datetime
from collections.abc import Sequence

from studyos.core.exceptions import ValidationError
from studyos.database.models import Problem
from studyos.services.problem_attachment_service import ImageUpload, ProblemAttachmentService
from studyos.services.problem_service import ProblemService


def image_question_title(filename: str) -> str:
    """为只有图片的题目生成可辨认的展示标题。"""

    clean_name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    stem = "" if clean_name.startswith(".") and clean_name.count(".") == 1 else PurePath(clean_name).stem.strip(" .")
    return f"图片题目 · {stem or datetime.now().strftime('%Y%m%d-%H%M%S')}"


class ProblemCaptureService:
    """创建题目后保存图片，失败时尽力删除新题目。"""

    def __init__(self, problem_service: ProblemService,
                 attachment_service: ProblemAttachmentService) -> None:
        self.problem_service = problem_service
        self.attachment_service = attachment_service

    def capture(self, *, course_id: int, question: str,
                uploads: Sequence[ImageUpload], **metadata: object) -> Problem:
        """支持纯文字、纯图片和文字加图片。"""

        if not question.strip() and not uploads:
            raise ValidationError("请输入题目文字或上传至少一张题目图片。")
        title = question.strip() or image_question_title(uploads[0].filename)
        problem = self.problem_service.create_problem(
            course_id=course_id, question=title, **metadata
        )
        if uploads:
            try:
                self.attachment_service.add_images(problem.id, uploads)
            except Exception:
                try:
                    self.problem_service.delete_problem(problem.id)
                except Exception:
                    import logging
                    logging.getLogger(__name__).exception("图片保存失败，清理新题目也失败：%s", problem.id)
                raise
        return self.problem_service.get_problem(problem.id) or problem
