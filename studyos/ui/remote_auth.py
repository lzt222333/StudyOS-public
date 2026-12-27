"""StudyOS 私人远程访问的本地密码门。"""

from __future__ import annotations

from getpass import getpass
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import tomllib

import streamlit as st


PASSWORD_SETTING = "STUDYOS_REMOTE_PASSWORD_HASH"
AUTH_STATE_KEY = "studyos_remote_authenticated"
ITERATIONS = 260_000
PROJECT_ROOT = Path(__file__).resolve().parents[2]
SECRETS_PATH = PROJECT_ROOT / ".streamlit" / "secrets.toml"
_SETTING_LINE = re.compile(r'^STUDYOS_REMOTE_PASSWORD_HASH\s*=\s*"[^"]*"\s*$', re.MULTILINE)


def make_password_record(password: str, *, salt: bytes | None = None) -> str:
    """生成只包含盐和密码派生值的本地配置记录。"""

    if not 8 <= len(password) <= 256:
        raise ValueError("访问密码长度须为 8 至 256 个字符。")
    salt = salt if salt is not None else secrets.token_bytes(16)
    if len(salt) != 16:
        raise ValueError("密码盐长度无效。")
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def _parse_record(record: str) -> tuple[bytes, bytes] | None:
    try:
        algorithm, rounds, salt_hex, digest_hex = record.split("$")
        if algorithm != "pbkdf2_sha256" or rounds != str(ITERATIONS):
            return None
        salt, digest = bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)
        if len(salt) != 16 or len(digest) != 32:
            return None
        return salt, digest
    except (AttributeError, ValueError):
        return None


def verify_password(password: str, record: str) -> bool:
    """验证输入；派生值使用固定时间比较。"""

    parsed = _parse_record(record)
    if parsed is None or len(password) > 256:
        return False
    salt, expected = parsed
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return hmac.compare_digest(actual, expected)


def load_password_record() -> str | None:
    """优先读取环境变量，其次每次读取本机密码配置以支持即时换密。"""

    value = os.environ.get(PASSWORD_SETTING)
    if value is None:
        try:
            value = tomllib.loads(SECRETS_PATH.read_text(encoding="utf-8")).get(PASSWORD_SETTING)
        except (OSError, tomllib.TOMLDecodeError):
            return None
    if not isinstance(value, str) or _parse_record(value) is None:
        return None
    return value


def record_fingerprint(record: str) -> str:
    """密码配置变化时，让旧浏览器会话重新登录。"""

    return hashlib.sha256(record.encode("ascii")).hexdigest()


def render_login_gate() -> bool:
    """在任何学习数据读取前要求当前浏览器会话通过密码验证。"""

    record = load_password_record()
    if record is None:
        st.title("StudyOS")
        st.error("访问密码尚未在电脑上设置。请先完成本地密码配置。")
        return False
    if st.session_state.get(AUTH_STATE_KEY) == record_fingerprint(record):
        return True

    st.title("StudyOS")
    st.caption("请输入访问密码。")
    with st.form("studyos_remote_login", clear_on_submit=True):
        password = st.text_input("访问密码", type="password", max_chars=256)
        submitted = st.form_submit_button("登录", type="primary")
    if submitted:
        if verify_password(password, record):
            st.session_state[AUTH_STATE_KEY] = record_fingerprint(record)
            st.rerun()
        else:
            st.error("访问密码不正确。")
    return False


def render_logout_button() -> None:
    """允许当前浏览器会话退出。"""

    if st.button("退出登录", key="studyos_remote_logout", width="stretch"):
        st.session_state.pop(AUTH_STATE_KEY, None)
        st.rerun()


def _save_record(record: str) -> None:
    """只把派生值写入本机 secrets 文件，不保存明文密码。"""

    SECRETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    setting_line = f'{PASSWORD_SETTING} = "{record}"'
    if SECRETS_PATH.exists():
        existing = SECRETS_PATH.read_text(encoding="utf-8")
        if _SETTING_LINE.search(existing):
            content = _SETTING_LINE.sub(setting_line, existing, count=1)
        elif PASSWORD_SETTING in existing:
            raise ValueError("现有密码配置格式无法安全更新，请先检查 secrets.toml。")
        else:
            content = setting_line + "\n" + existing
    else:
        content = setting_line + "\n"
    SECRETS_PATH.write_text(content, encoding="utf-8")


def main() -> None:
    """由用户在本机终端交互设置密码，输入不会回显。"""

    password = getpass("设置 StudyOS 访问密码（至少 8 个字符）：")
    confirmation = getpass("再次输入访问密码：")
    if password != confirmation:
        raise SystemExit("两次输入不一致，未保存密码。")
    try:
        _save_record(make_password_record(password))
    except ValueError as error:
        raise SystemExit(str(error)) from None
    print("访问密码已在本机设置。请不要把密码发送到聊天中。")


if __name__ == "__main__":
    main()
