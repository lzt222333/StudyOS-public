"""批量文本格式与原文保真测试。"""

import pytest
from studyos.importers.problem_text import ProblemImportCandidate, parse_problem_text


@pytest.mark.parametrize("text, expected", [
    ("单题", [("单题", None)]),
    ("第一题\n---\n第二题\n---\n第三题", [("第一题", None), ("第二题", None), ("第三题", None)]),
    ("题目：什么？\n答案：这样。", [("什么？", "这样。")]),
    ("题目:why?\n答案:because", [("why?", "because")]),
    ("题目：只有题目", [("只有题目", None)]),
    ("题目：第一行\n第二行\n答案：第一行\n第二行", [("第一行\n第二行", "第一行\n第二行")]),
    ("题目：写函数\n答案：def f():\n    return 'λ中文'", [("写函数", "def f():\n    return 'λ中文'")]),
    ("没有标签\n答案：不猜测", [("没有标签\n答案：不猜测", None)]),
    ("\n---\n---\n\n---", []),
    ("α русский 中文 😃\r\n---\r\nβ", [("α русский 中文 😃", None), ("β", None)]),
    ("x---y", [("x---y", None)]),
    ("题目：\n答案：答案", [("", "答案")]),
    ("题目：题目\n答案：", [("题目", None)]),
])
def test_parse(text, expected):
    assert parse_problem_text(text) == [ProblemImportCandidate(*item) for item in expected]
