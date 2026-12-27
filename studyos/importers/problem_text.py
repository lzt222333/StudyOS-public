"""透明的题目文本格式解析，不访问数据库。"""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class ProblemImportCandidate:
    """等待用户确认的单题候选项。"""

    question: str
    answer: str | None = None


def parse_problem_text(text: str) -> list[ProblemImportCandidate]:
    """独占一行的 --- 分题；仅块首题目标签启用答案解析。"""

    candidates = []
    for block in re.split(r"(?m)^[ \t]*---[ \t]*\r?$", text):
        block = block.strip()
        if not block:
            continue
        label = re.match(r"题目[:：][ \t]*", block)
        if label is None:
            candidates.append(ProblemImportCandidate(block))
            continue
        body = block[label.end():]
        parts = re.split(r"(?m)^答案[:：][ \t]*", body, maxsplit=1)
        candidates.append(ProblemImportCandidate(
            parts[0].strip(), parts[1].strip() or None if len(parts) == 2 else None
        ))
    return candidates
