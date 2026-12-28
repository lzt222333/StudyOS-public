"""Loopback-only disposable Android demo. Optional read-only adb check. No real model."""
import argparse
import asyncio
import multiprocessing
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

ANSWER = "【流程演示】这是固定回复，不会识图或解题。可继续追问以检查会话。"


def serve(root, listener, token, pipe):
    # Isolate even the default session created at import time, in this child only.
    from studyos.core import config

    config.PROJECT_ROOT = root
    config.DEFAULT_SETTINGS_PATH = root / "demo.yaml"
    config.DEFAULT_SETTINGS_PATH.write_text("{}\n", encoding="utf-8")

    import uvicorn
    from studyos.ai.fake_provider import FakeAIProvider
    from studyos.ai.types import ConversationTurnResult
    from studyos.api.app import create_app
    from studyos.database.session import engine, init_database, SessionLocal
    from studyos.services.course_service import CourseService

    init_database(engine)
    courses = CourseService(SessionLocal)
    if not courses.list_courses():
        for name in ("电路基础", "概率论"):
            courses.create_course(name)
    provider = FakeAIProvider(text=ANSWER, structured=ConversationTurnResult(answer=ANSWER))
    app = create_app(session_factory=SessionLocal, token=token, provider=provider)
    server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error",
                                          proxy_headers=False))
    # Windows cannot register the same shared listener with a second process's
    # IO completion port after restart. Keep the port reserved and use select.
    def listen():
        asyncio.run(server.serve(sockets=[listener]), loop_factory=asyncio.SelectorEventLoop)

    thread = threading.Thread(target=listen, daemon=True)
    thread.start()
    try:
        while not server.started:
            if not thread.is_alive():
                raise RuntimeError("Demo failed to start")
            time.sleep(.05)
        pipe.send(True)
        pipe.recv()
    finally:
        server.should_exit = True
        thread.join(10)
        engine.dispose()
        pipe.close()


def console(url, token):
    print("StudyOS DEMO | FakeAIProvider | synthetic files only | fixed replies", flush=True)
    print(url, flush=True)
    if sys.stdout.isatty():
        print("Temporary token:", token)
    return input("r = restart demo, q = quit and erase demo data > ").strip().lower()


def run(port, control=console):
    with socket.socket() as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind(("127.0.0.1", port))
            listener.listen()
        except OSError:
            raise SystemExit("Cannot bind demo port. Leave existing services running; use --port 0.")
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        token = secrets.token_hex(20)
        ctx = multiprocessing.get_context("spawn")
        with tempfile.TemporaryDirectory(prefix="studyos-demo-") as folder:
            while True:
                parent, child = ctx.Pipe()
                worker = ctx.Process(target=serve, args=(Path(folder), listener, token, child))
                worker.start()
                child.close()
                try:
                    if not parent.poll(45) or not parent.recv():
                        raise RuntimeError("Demo startup timed out")
                    action = control(url, token)
                    while action not in ("r", "q"):
                        action = control(url, token)
                finally:
                    if worker.is_alive():
                        try:
                            parent.send("stop")
                        except OSError:
                            pass
                    parent.close()
                    worker.join(15)
                    if worker.is_alive():
                        worker.terminate()
                        worker.join()
                if worker.exitcode:
                    raise RuntimeError("Demo process stopped unexpectedly")
                if action == "q":
                    return


def check_usb(serial):
    """Return a safe diagnostic. Never start the demo or change a mapping."""
    adb = shutil.which("adb.exe" if sys.platform == "win32" else "adb")
    if not adb:
        return "找不到 adb。请安装 Android SDK Platform-Tools，将 platform-tools 加入 PATH，重新打开 PowerShell。"

    def query(*args):
        return subprocess.run([adb, *args], capture_output=True, timeout=10,
                              check=True).stdout.decode("utf-8", errors="replace").splitlines()

    try:
        rows = [line.split() for line in query("devices") if line.strip()]
        if not rows or rows[0] != ["List", "of", "devices", "attached"]:
            return "无法识别 adb 输出，请用 adb devices 检查 Platform-Tools。"
        devices = rows[1:]
        if not devices:
            return "没有设备。请检查 USB 数据线、连接和测试设备的 USB 调试设置。"
        if not serial and len(devices) > 1:
            return "发现多台设备。用 adb devices 确认测试设备，再运行 python -m scripts.mobile_demo --check-usb SERIAL。"
        matches = [row for row in devices if not serial or row[0] == serial]
        if len(matches) != 1 or len(matches[0]) < 2:
            return "无法唯一定位指定设备。请用 adb devices 核对 SERIAL。"
        target, state = matches[0][:2]
        if state == "unauthorized":
            return "设备未授权。请解锁专用测试设备，核实电脑指纹后再确认 USB 调试授权。"
        if state != "device":
            return "设备未就绪。请检查连接，等待 adb devices 显示 device 后再试。"
        for line in query("-s", target, "reverse", "--list"):
            if not line.strip():
                continue
            fields = line.split()
            if len(fields) not in (2, 3) or ":" not in fields[-2]:
                return "无法确认映射状态。请用 adb -s SERIAL reverse --list 核对，暂勿建立映射。"
            if fields[-2] == "tcp:18765":
                return "设备端口 18765 已有映射。请保留原映射，改用空闲的测试设备或等待原映射释放。"
    except (OSError, subprocess.SubprocessError):
        return "adb 查询失败或超时。请检查 Platform-Tools 和设备连接，再运行预检。"
    return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-usb", nargs="?", const="", metavar="SERIAL",
                      help="Only inspect adb devices and reverse mappings, then exit")
    mode.add_argument("--port", type=int, default=0, help="0 selects an available loopback port")
    args = parser.parse_args()
    if args.check_usb is not None:
        # A redirected Windows stream can use a code page without Chinese.
        try:
            "预检".encode(sys.stdout.encoding)
        except UnicodeEncodeError:
            sys.stdout.reconfigure(encoding="utf-8")
        problem = check_usb(args.check_usb)
        if problem:
            print(problem)
            raise SystemExit(1)
        print("预检通过。设备端口 18765 未见映射，尚未建立连接。请按说明使用 --no-rebind。")
        raise SystemExit(0)
    if not 0 <= args.port <= 65535:
        parser.error("Invalid port")
    try:
        run(args.port)
    except (KeyboardInterrupt, EOFError):
        pass
