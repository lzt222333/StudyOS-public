"""Synthetic smoke for Python 3.12. No Android device or model required."""
import base64
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from unittest.mock import patch
from urllib.request import build_opener, ProxyHandler, Request

from PIL import Image

from scripts import mobile_demo

CLI = [sys.executable, "-m", "scripts.mobile_demo"]


def preflight():
    # Exercise the real CLI with adb absent even if the runner has platform-tools.
    with tempfile.TemporaryDirectory() as empty:
        for encoding, expected in (("cp1252", "utf-8"), ("gbk", "gbk")):
            result = subprocess.run(CLI + ["--check-usb"], capture_output=True, timeout=15,
                                    env=dict(os.environ, PATH=empty, PYTHONIOENCODING=encoding))
            assert result.returncode == 1 and not result.stderr
            assert "找不到 adb" in result.stdout.decode(expected)

    def check(devices, mappings="", serial=None):
        def fake(argv, **kwargs):
            assert kwargs["check"] and kwargs["timeout"] == 10
            if argv[1:] == ["devices"]:
                output = "List of devices attached\n" + devices
            else:
                assert argv[1:] == ["-s", "demo", "reverse", "--list"]
                output = mappings
            return subprocess.CompletedProcess(argv, 0, output.encode())
        with patch("shutil.which", return_value="fake-adb"), patch("subprocess.run", fake):
            return mobile_demo.check_usb(serial)

    many = "demo device\nsecond device"
    assert "没有设备" in check("")
    assert "未授权" in check("demo unauthorized")
    assert "未就绪" in check("demo offline")
    assert "多台" in check(many)
    assert check(many, serial="demo") is None
    assert "已有映射" in check("demo device", "usb tcp:18765 tcp:9000")
    assert check("demo device", "usb tcp:9000 tcp:18765") is None
    print("PASS redirected CLI and read-only adb substitutes")


def service():
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        reserved.listen()
        busy = subprocess.run(CLI + ["--port", str(reserved.getsockname()[1])],
                              input=b"q\n", capture_output=True, timeout=45)
        assert busy.returncode and b"Cannot bind demo port" in busy.stderr
    proc = subprocess.run(CLI + ["--port", "18765"], input=b"r\nq\n",
                          capture_output=True, timeout=100)
    assert proc.returncode == 0 and proc.stdout.count(b"http://127.0.0.1:18765") == 2
    assert b"Temporary token:" not in proc.stdout
    print("PASS occupied port, CLI startup, restart and quit without logging credentials")

    image = io.BytesIO()
    Image.new("RGB", (96, 48), "navy").save(image, "PNG")
    original = image.getvalue()
    opener = build_opener(ProxyHandler({}))
    cid = None

    def control(url, token):
        nonlocal cid

        def call(path, payload=None, binary=False):
            body = json.dumps(payload).encode() if payload else None
            req = Request(url + "/api/v1/" + path, data=body,
                          headers={"Authorization": "Bearer " + token,
                                   "Content-Type": "application/json"})
            with opener.open(req, timeout=10) as response:
                return response.read() if binary else json.load(response)

        course = next(c["id"] for c in call("courses") if c["name"] == "电路基础")
        if cid is None:
            call("conversations/turns", dict(course_id=course, client_message_id="first",
                 text="讲解图片", images=[dict(filename="Trial.png", content_type="image/png",
                 data_base64=base64.b64encode(original).decode())]))
            cid = call("conversations")[0]["id"]
            return "r"
        call("conversations/turns", dict(course_id=course, conversation_id=cid,
             client_message_id="next", text="继续追问"))
        row, = call("conversations")
        assert row["course_id"] == course and row["id"] == cid
        messages = call(f"conversations/{cid}/messages")["messages"]
        assert [m["content"] for m in messages] == [
            "讲解图片", mobile_demo.ANSWER, "继续追问", mobile_demo.ANSWER]
        attachment, = messages[0]["attachments"]
        assert call(f"conversation-attachments/{attachment['id']}", binary=True) == original
        return "q"

    mobile_demo.run(0, control)
    print("PASS original PNG bytes, demo replies and same course thread across restart")


if __name__ == "__main__":
    assert sys.version_info[:2] == (3, 12) and __debug__
    print("Python", sys.version.split()[0], sys.platform,
          "Unicode path:", not str(Path.cwd()).isascii(), "space:", " " in str(Path.cwd()))
    preflight()
    service()
