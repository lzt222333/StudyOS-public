"""只按角色标签提取聊天消息与问答候选，不做语义判断。"""

from dataclasses import dataclass
import re


MAX_CHAT_CHARACTERS = 500_000


class ChatParseError(ValueError):
    """聊天文本无法按支持的格式解析。"""


@dataclass(frozen=True)
class ChatMessage:
    """一条已识别并合并相邻同角色内容的消息。"""

    role: str
    content: str


@dataclass(frozen=True)
class ChatImportCandidate:
    """等待用户审阅的问答候选。"""

    question: str
    answer: str | None
    source_index: int


@dataclass(frozen=True)
class ChatParseResult:
    """解析结果与可供界面展示的计数。"""

    messages: tuple[ChatMessage, ...]
    candidates: tuple[ChatImportCandidate, ...]
    unpaired_user_count: int
    ignored_system_count: int
    unpaired_assistant_count: int


_ROLE_NAMES = (
    r"ChatGPT[ \t]+said|You[ \t]+said|ChatGPT[ \t]*说|你说|"
    r"Assistant|ChatGPT|Human|System|User|You|AI|用户|助手"
)
_ROLE_LINE = re.compile(
    rf"^[ \t]{{0,3}}(?:"
    rf"\#{{2,3}}[ \t]+(?P<heading>{_ROLE_NAMES})[ \t]*[:：]?[ \t]*|"
    rf"\*\*(?P<bold>{_ROLE_NAMES})[ \t]*[:：][ \t]*\*\*[ \t]*|"
    rf"(?P<plain>{_ROLE_NAMES})[ \t]*[:：][ \t]*"
    rf")(?P<inline>.*)$",
    re.IGNORECASE,
)
_FENCE_LINE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})(.*)$")


def _role_from_label(label: str) -> str:
    """将多语言标签归一成三种角色。"""

    normalized = " ".join(label.casefold().split())
    if normalized in {"user", "you", "human", "you said", "用户", "你说"}:
        return "user"
    if normalized == "system":
        return "system"
    return "assistant"


def _role_line(line: str) -> tuple[str, str] | None:
    """只在整行开头识别有限的角色标签。"""

    match = _ROLE_LINE.match(line)
    if match is None:
        return None
    label = match.group("heading") or match.group("bold") or match.group("plain")
    return _role_from_label(label), match.group("inline")


def _append_message(messages: list[ChatMessage], role: str | None, lines: list[str]) -> None:
    """丢弃空消息并合并连续同角色消息。"""

    content = "".join(lines).strip()
    if role is None or not content:
        return
    if messages and messages[-1].role == role:
        previous = messages[-1]
        messages[-1] = ChatMessage(role, f"{previous.content}\n\n{content}")
    else:
        messages.append(ChatMessage(role, content))


def parse_chat_text(text: str) -> ChatParseResult:
    """识别角色、保护 fenced code block，再按相邻 User/Assistant 配对。"""

    if not isinstance(text, str) or not text.strip():
        raise ChatParseError("请粘贴聊天记录。")
    if len(text) > MAX_CHAT_CHARACTERS:
        raise ChatParseError(f"聊天记录不能超过 {MAX_CHAT_CHARACTERS:,} 个字符。")

    messages: list[ChatMessage] = []
    role: str | None = None
    content_lines: list[str] = []
    fence_char: str | None = None
    fence_length = 0
    recognized = 0

    for original_line in text.splitlines(keepends=True):
        line = original_line.rstrip("\r\n")
        newline = original_line[len(line):]
        fence = _FENCE_LINE.match(line)
        if fence_char is not None:
            content_lines.append(original_line)
            if (
                fence is not None
                and fence.group(1)[0] == fence_char
                and len(fence.group(1)) >= fence_length
                and not fence.group(2).strip()
            ):
                fence_char = None
            continue
        if fence is not None:
            fence_char = fence.group(1)[0]
            fence_length = len(fence.group(1))
            content_lines.append(original_line)
            continue
        marker = _role_line(line)
        if marker is None:
            content_lines.append(original_line)
            continue
        recognized += 1
        _append_message(messages, role, content_lines)
        role, inline = marker
        content_lines = [inline + newline] if inline else []

    _append_message(messages, role, content_lines)
    if not recognized:
        raise ChatParseError(
            "没有识别到支持的聊天角色标签。如果这只是单道题，请使用“快速录题”或“批量题目导入”。"
        )

    candidates: list[ChatImportCandidate] = []
    pending_user: tuple[int, str] | None = None
    unpaired_user = ignored_system = unpaired_assistant = 0
    for index, message in enumerate(messages):
        if message.role == "user":
            if pending_user is not None:
                candidates.append(ChatImportCandidate(pending_user[1], None, pending_user[0]))
                unpaired_user += 1
            pending_user = (index, message.content)
        elif message.role == "assistant":
            if pending_user is None:
                unpaired_assistant += 1
            else:
                candidates.append(ChatImportCandidate(pending_user[1], message.content, pending_user[0]))
                pending_user = None
        else:
            ignored_system += 1
            if pending_user is not None:
                candidates.append(ChatImportCandidate(pending_user[1], None, pending_user[0]))
                unpaired_user += 1
                pending_user = None
    if pending_user is not None:
        candidates.append(ChatImportCandidate(pending_user[1], None, pending_user[0]))
        unpaired_user += 1

    return ChatParseResult(
        tuple(messages), tuple(candidates), unpaired_user,
        ignored_system, unpaired_assistant,
    )
