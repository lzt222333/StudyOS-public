"""聊天纯文本解析器的角色、代码块、配对和长度测试。"""

import pytest

from studyos.importers.chat_text import (
    MAX_CHAT_CHARACTERS, ChatParseError, parse_chat_text,
)


@pytest.mark.parametrize("user_label,assistant_label", [
    ("User:", "Assistant:"),
    ("You:", "ChatGPT:"),
    ("Human:", "AI:"),
    ("You said:", "ChatGPT said:"),
    ("用户：", "助手："),
    ("用户:", "助手:"),
    ("你说：", "ChatGPT 说："),
    ("## User", "### Assistant"),
    ("### User", "## Assistant"),
    ("**User:**", "**Assistant:**"),
])
def test_supported_role_labels(user_label, assistant_label):
    result = parse_chat_text(f"{user_label}\n题目\n\n{assistant_label}\n答案")
    assert [(item.role, item.content) for item in result.messages] == [
        ("user", "题目"), ("assistant", "答案")
    ]
    assert [(item.question, item.answer) for item in result.candidates] == [("题目", "答案")]


def test_multiline_code_math_and_unicode_are_preserved():
    text = (
        "User:\n请解释这段代码为什么报错：\n\ndef test():\n    print(x)\n\n"
        "以及 ∫ Σ Ω U_th R_th。\nAssistant:\n因为 x 未定义。\n\n"
        "```python\ndef solve():\n    return Ω\n```\n"
    )
    result = parse_chat_text(text)
    assert result.candidates[0].question == (
        "请解释这段代码为什么报错：\n\ndef test():\n    print(x)\n\n以及 ∫ Σ Ω U_th R_th。"
    )
    assert result.candidates[0].answer == "因为 x 未定义。\n\n```python\ndef solve():\n    return Ω\n```"


def test_fenced_python_code_does_not_create_roles():
    text = '''User:
为什么以下程序错误？
Assistant:
```python
text = """
User:
this is not a role
"""
print(text)
```
'''
    result = parse_chat_text(text)
    assert len(result.messages) == 2
    assert len(result.candidates) == 1
    assert "User:\nthis is not a role" in result.candidates[0].answer


def test_tilde_fence_and_longer_closing_fence():
    text = "User:\n问题\nAssistant:\n~~~~python\nUser:\n代码\n~~~~~\n结束"
    result = parse_chat_text(text)
    assert len(result.candidates) == 1
    assert "User:\n代码" in result.candidates[0].answer
    assert result.candidates[0].answer.endswith("结束")


def test_consecutive_same_role_messages_merge_and_empty_are_ignored():
    result = parse_chat_text(
        "User:\n第一段\nUser:\n补充一下\nAssistant:\n第一段答复\nAssistant:\n第二段答复\nUser:\n"
    )
    assert len(result.messages) == 2
    assert result.candidates[0].question == "第一段\n\n补充一下"
    assert result.candidates[0].answer == "第一段答复\n\n第二段答复"


def test_unpaired_messages_and_system_context():
    result = parse_chat_text(
        "Assistant:\n开场白\nSystem:\n请保持简短\nUser:\n第一题\n"
        "System:\n另一条指令\nAssistant:\n孤立答复\nUser:\n第二题"
    )
    assert [(item.question, item.answer) for item in result.candidates] == [
        ("第一题", None), ("第二题", None)
    ]
    assert result.unpaired_user_count == 2
    assert result.unpaired_assistant_count == 2
    assert result.ignored_system_count == 2


def test_chitchat_is_not_filtered():
    result = parse_chat_text("User:\n好的\nAssistant:\n不客气")
    assert [(item.question, item.answer) for item in result.candidates] == [("好的", "不客气")]


@pytest.mark.parametrize("text,pattern", [
    ("", "请粘贴"),
    ("普通文章，没有标签。", "没有识别到"),
])
def test_empty_or_unmarked_text_is_rejected(text, pattern):
    with pytest.raises(ChatParseError, match=pattern):
        parse_chat_text(text)


def test_over_limit_text_is_rejected():
    with pytest.raises(ChatParseError, match="不能超过"):
        parse_chat_text("x" * (MAX_CHAT_CHARACTERS + 1))


def test_real_study_conversation_keeps_original_chinese_and_answer():
    text = (
        "User:\n为什么概率为 0 不代表事件一定不可能发生？\n"
        "Assistant:\n在连续型概率空间中，单点事件概率可以为 0，但仍可能发生。\n\n"
        "User:\n如果图上是两个电流源应该怎么置零？\n"
        "Assistant:\n独立电流源置零时开路，分别处理两个源。"
    )
    result = parse_chat_text(text)
    assert len(result.candidates) == 2
    assert result.candidates[0].question == "为什么概率为 0 不代表事件一定不可能发生？"
    assert result.candidates[0].answer.startswith("在连续型概率空间中")
    assert result.candidates[1].question == "如果图上是两个电流源应该怎么置零？"
    assert "独立电流源置零时开路" in result.candidates[1].answer


def test_inline_role_content_and_crlf():
    result = parse_chat_text("You said: Почему ток?\r\nChatGPT said: Ток = 2 А")
    assert result.candidates[0].question == "Почему ток?"
    assert result.candidates[0].answer == "Ток = 2 А"
