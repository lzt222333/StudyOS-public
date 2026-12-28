"""Disposable API 34 CI emulator only. Run as python -m scripts.preview_smoke."""
import base64
import hashlib
import io
import os
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import httpx
from PIL import Image, ImageDraw

from scripts.mobile_demo import ANSWER, run

TRIAL = "--trial" in sys.argv[1:]
PROXY_ID = "com.studyos.android.minimal.preview02r1"
TRIAL_ID = "com.studyos.android.minimal.publictrial"
PACKAGE = TRIAL_ID if TRIAL else PROXY_ID
COURSE = "电路基础"
BOARD = "Trial.png" if TRIAL else "Circuit.png"
FIRST, NEXT = ("TrialOne", "TrialTwo") if TRIAL else ("BoardOne", "FollowTwo")


def picture():
    image = Image.new("RGB", (480, 280), "white")
    pen = ImageDraw.Draw(image)
    pen.rectangle((55, 65, 425, 215), outline="navy", width=5)
    pen.rectangle((175, 44, 305, 86), fill="white", outline="navy", width=4)
    pen.text((180, 115), "R = 20 ohm" if TRIAL else "R = 10 ohm", fill="black", font_size=23)
    data = io.BytesIO()
    image.save(data, format="PNG")
    return data.getvalue()


def verify(api, turns, original_id=None, with_image=True):
    rows = api.get("conversations").raise_for_status().json()
    assert len(rows) == 1 and rows[0]["course_name"] == COURSE
    cid = rows[0]["id"]
    assert original_id is None or cid == original_id
    messages = api.get(f"conversations/{cid}/messages").raise_for_status().json()["messages"]
    assert len(messages) == turns * 2
    for index, question in enumerate([FIRST, NEXT][:turns]):
        user, reply = messages[2 * index:2 * index + 2]
        assert user["role"] == "user" and user["content"] == question
        assert reply["role"] == "assistant" and ANSWER in reply["content"]
        assert user["conversation_id"] == reply["conversation_id"] == cid
    if not with_image:
        assert not messages[0]["attachments"]
        return cid
    attachment, = messages[0]["attachments"]
    assert attachment["mime_type"] == "image/png"
    raw = api.get(f"conversation-attachments/{attachment['id']}").raise_for_status().content
    assert raw == picture()
    return cid


def api_test(api):
    course = next(c for c in api.get("courses").json() if c["name"] == COURSE)
    payload = dict(course_id=course["id"], client_message_id="first", text=FIRST,
                   images=[dict(filename=BOARD, content_type="image/png",
                                data_base64=base64.b64encode(picture()).decode())])
    api.post("conversations/turns", json=payload).raise_for_status()
    cid = verify(api, 1)
    api.post("conversations/turns", json=dict(course_id=course["id"], conversation_id=cid,
             client_message_id="second", text=NEXT)).raise_for_status()
    verify(api, 2, cid)


def adb(*args):
    try:
        result = subprocess.run(["adb", "-s", "emulator-5554", *map(str, args)],
                                capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise RuntimeError("Emulator timed out: " + args[0]) from None
    if result.returncode:
        raise RuntimeError("Emulator command failed: " + args[0])
    return result.stdout.decode(errors="replace").strip()


def shell(*args):
    return adb("shell", *args)


def wait_for(stage, predicate):
    nodes = []
    missing = 0
    end = time.monotonic() + 48
    while time.monotonic() < end:
        path = "/data/local/tmp/preview-ui.xml"
        shell("rm", "-f", path)
        # During picker transitions dump can exit successfully without a file.
        # Read only a fresh snapshot. Never replay the preceding UI action.
        shell("uiautomator", "dump", path)
        try:
            xml = shell(f'if test -s {path}; then cat {path}; fi')
        finally:
            shell("rm", "-f", path)
        if "</hierarchy>" not in xml:
            missing += 1
        if "<hierarchy" in xml:
            xml = xml[xml.index("<hierarchy"):]
        if "</hierarchy>" in xml:
            tree = ElementTree.fromstring(xml.split("</hierarchy>")[0] + "</hierarchy>")
            nodes = [node.attrib for node in tree.iter("node")]
            match = predicate(nodes)
            if match:
                if missing:
                    print("Missing UI snapshots before match:", missing, flush=True)
                return match
        time.sleep(.35)
    # Do not publish UI text, credentials, XML or logcat.
    packages = {node.get("package") for node in nodes}
    focus = next((line for line in shell("dumpsys", "window").splitlines()
                  if "mCurrentFocus=" in line), "")
    print("UI timeout:", stage, "missing:", missing, "nodes:", len(nodes), "app:", PACKAGE in packages,
          "focused:", PACKAGE in focus, "system:", "com.android.systemui" in packages,
          "dialog:", "android" in packages, "anr:", "Application Not Responding" in focus,
          "picker:", any("documentsui" in (name or "") for name in packages),
          "crash:", PACKAGE in shell("logcat", "-b", "crash", "-d"), flush=True)
    raise TimeoutError(stage)


def find(label, partial=False):
    def locate(nodes):
        for node in nodes:
            values = [node["text"], node["content-desc"]]
            if node["enabled"] == "true" and any(
                    (label in v if partial else label == v) for v in values):
                return node
    return wait_for(label, locate)


def tap(node):
    x, y, right, bottom = map(int, re.findall(r"\d+", node["bounds"]))
    shell("input", "tap", (x + right) // 2, (y + bottom) // 2)


def picker_target(matches, name):
    # DocumentsUI can expose a separate preview button before the actual file.
    names = (name, Path(name).stem)
    candidates = [n for n in matches if n["enabled"] == "true"
                  and "preview" not in (n.get("resource-id", "") + n["content-desc"]).lower()
                  and not n.get("class", "").endswith("ImageButton")]
    for key in ("text", "content-desc"):
        exact = [n for n in candidates if n[key] in names]
        if len(exact) == 1:
            return exact[0]
    return candidates[0] if len(candidates) == 1 else None


def clipped(node, viewport):
    x, y, r, b = map(int, re.findall(r"-?\d+", node["bounds"]))
    left, top, right, bottom = viewport
    x, y, r, b = max(left, x), max(top, y), min(right, r), min(bottom, b)
    if r-x >= 16 and b-y >= 16:
        return dict(node, bounds=f"[{x},{y}][{r},{b}]")


def pick_download(name, action="＋ 添加", viewport=None):
    tap(find(action))
    stem = Path(name).stem

    def locate(nodes):
        documents = [n for n in nodes if "documentsui" in n["package"]]
        matches = [n for n in documents if any(stem in n[k] for k in ("text", "content-desc"))]
        if viewport:
            state["geometry"] = [(n["bounds"], n["clickable"], "preview" in
                                  (n["resource-id"] + n["content-desc"]).lower()) for n in matches]
            matches = [c for n in matches if (c := clipped(n, viewport))]
        state.update(visible=len(documents), matching=len(matches),
                     recent=any(n["text"] == "Recent" for n in documents),
                     titles=sum(n.get("resource-id", "").endswith(":id/title") for n in documents))
        target = picker_target(matches, name) if action == "添加图片" else next(
            (n for n in matches if n["enabled"] == "true"), None)
        if target:
            state["target"] = target["bounds"]
            state.update(title=target.get("resource-id", "").endswith(":id/title"),
                         text=stem in target["text"], description=stem in target["content-desc"])
            return target
        # Recent can omit a document even after MediaStore indexes it.
        if state["recent"] and not matches and not state.get("drawer"):
            return next((n for n in documents if n["content-desc"] in
                         ("Show roots", "Show navigation drawer", "Open navigation drawer")
                         and n["enabled"] == "true"), None)

    state = {}
    try:
        node = wait_for("indexed picker document", locate)
        if not state["matching"]:
            print("Recent missing fixture", state, flush=True)
            state["drawer"] = True
            tap(node)
            tap(wait_for("Downloads root", lambda ns: next(
                (n for n in ns if "documentsui" in n["package"] and n["text"] == "Downloads"
                 and n["enabled"] == "true"), None)))
            node = wait_for("Downloads document", locate)
        assert state["matching"] and (state["text"] or state["description"])
        print("Picker match", state, flush=True)
        tap(node)
    except TimeoutError:
        print("Picker diagnostics", state, flush=True)
        raise


def enter(value, index=0):
    def field(nodes):
        edits = [n for n in nodes if n["class"] == "android.widget.EditText" and n["enabled"] == "true"]
        return edits[index] if len(edits) > index else None
    tap(wait_for("editable field", field))
    shell("input", "text", value)



def launch():
    shell("input", "keyevent", "KEYCODE_WAKEUP")
    shell("wm", "dismiss-keyguard")
    status = shell("am", "start", "-W", "-n", PACKAGE + "/com.studyos.android.MinimalActivity")
    if "Status: ok" not in status:
        raise RuntimeError("Activity launch did not report success")
    print("PASS activity launch", flush=True)


def local_board():
    paths = shell("run-as", PACKAGE, "find", "files/minimal", "-type", "f").splitlines()
    path, = paths
    assert re.fullmatch(r"files/minimal/[0-9a-f]+/[0-9a-f-]+__" + re.escape(BOARD), path)
    digest = shell("run-as", PACKAGE, "sha256sum", path).split()[0]
    assert digest == hashlib.sha256(picture()).hexdigest()
    return path, digest


def exercise(api, url, token):
    assert os.environ.get("GITHUB_ACTIONS") == "true" and __debug__
    assert shell("getprop", "ro.boot.qemu") == "1" or shell("getprop", "ro.kernel.qemu") == "1"
    assert shell("getprop", "ro.build.version.sdk") == "34"
    assert not shell("pm", "list", "packages", PACKAGE)
    apk = Path("android/app/build/outputs/apk/debug/app-debug.apk")
    coexist = sys.argv[1:] == ["--coexist"]
    upgrade = sys.argv[1:] == ["--trial", "--upgrade"]
    if upgrade:
        control_apk = apk
        builds = Path(os.environ["RUNNER_TEMP"])
        apk = builds / "trial-3.apk"
    if coexist:
        apk = Path(os.environ["RUNNER_TEMP"]) / "proxy.apk"
    with zipfile.ZipFile(apk) as archive:
        for name in archive.namelist():
            assert not name.lower().endswith((".db", ".sqlite", ".sqlite3", ".jks", ".keystore",
                                              ".pem", ".key", ".p12", ".env", ".log"))
            content = archive.read(name)
            assert not re.search(rb"PRIVATE KEY-----\s+[A-Za-z0-9+/]{48}|ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{50}", content)
    assert "Success" in adb("install", "-t", apk)
    if upgrade:
        from scripts import offline_smoke as offline
        pdf = ("电路讲义.pdf", offline.fixture("V = I R", "PDF"))
        offline.stage(BOARD, picture())
        offline.stage(*pdf)
    else:
        target = "/sdcard/Download/" + BOARD
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / BOARD
            source.write_bytes(picture())
            adb("push", source, target)
        shell("am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
              "-d", "file://" + target)
        for _ in range(40):
            if BOARD in shell("content", "query", "--uri", "content://media/external/images/media",
                              "--projection", "_display_name"):
                break
            time.sleep(.5)
        else:
            raise TimeoutError("MediaStore indexing")
    port = "tcp:" + url.rsplit(":", 1)[1]
    adb("reverse", "--no-rebind", port, port)
    try:
        launch()
        tap(find("设置"))
        enter(url)
        enter(token, 1)
        tap(find("连接"))
        wait_for("connected", lambda ns: any(
            n["content-desc"] == "发送问题" for n in ns))
        print("PASS connected through settings", flush=True)
        tap(find("课程"))
        tap(find(COURSE))
        find("还没有资料")
        files = []
        if upgrade:
            offline.add(COURSE, files, *pdf)
        with_image = True
        try:
            pick_download(BOARD)
        except TimeoutError as error:
            if not upgrade or str(error) not in {
                    "indexed picker document", "Downloads root", "Downloads document"}:
                raise
            # Only recover before a document was chosen, never after an import failure.
            assert "documentsui" in next(line for line in shell("dumpsys", "window").splitlines()
                                         if "mCurrentFocus=" in line)
            shell("input", "keyevent", "KEYCODE_BACK")
            offline.rows(files)
            tap(find("继续学习"))
            with_image = False
            print("PNG selection unverified. Checking upgrade with PDF and text.", flush=True)
        if with_image:
            files.append((BOARD, picture()))
            tap(find(f"用{BOARD} 提问"))
            find("移除 ", True)

        def snapshot():
            if not upgrade:
                return local_board()
            offline.check_storage(COURSE, files)
            return sorted(shell("run-as", PACKAGE, "find", "files/minimal", "-type", "f").splitlines())

        assert api.get("conversations").json() == []
        print("PASS system picker and explicit send boundary", flush=True)
        enter(FIRST)
        tap(find("发送问题"))
        find("流程演示", True)
        cid = verify(api, 1, with_image=with_image)
        print("PASS first answer, course, original PNG verified:", with_image, flush=True)
        before = snapshot()
        shell("am", "force-stop", PACKAGE)
        if upgrade:
            def installed(code):
                assert f"versionCode={code} " in shell("dumpsys", "package", PACKAGE)
                assert snapshot() == before
                verify(api, 1, cid, with_image)

            installed(3)
            rejected = subprocess.run(["adb", "-s", "emulator-5554", "install", "-r", control_apk],
                                      capture_output=True, timeout=90)
            assert rejected.returncode and b"INSTALL_FAILED_UPDATE_INCOMPATIBLE" in (
                rejected.stdout + rejected.stderr)
            installed(3)
            print("PASS different signer rejected, version 3 file and thread intact", flush=True)
            assert "Success" in adb("install", "-r", builds / "trial-4.apk")
            installed(4)
            print("PASS signed upgrade 3 to 4, file and thread intact", flush=True)
        if coexist:
            # The child starts its own disposable FastAPI server and SQLite DB.
            subprocess.run([sys.executable, "-m", "scripts.preview_smoke", "--trial"], check=True)
            assert shell("pm", "path", TRIAL_ID).startswith("package:")
            assert snapshot() == before
            verify(api, 1, cid, with_image)
            print("PASS both installs present, proxy file and original turn intact", flush=True)
        launch()
        wait_for("reconnect", lambda ns: any(n["content-desc"] == "发送问题" for n in ns))
        tap(find("继续学习 · " + COURSE, True))
        find("流程演示", True)
        find(FIRST)
        enter(NEXT)
        tap(find("发送问题"))
        find(NEXT)
        wait_for("follow-up reply", lambda ns: any("流程演示" in n["text"] for n in ns)
                 and any(n["content-desc"] == "添加图片" and n["enabled"] == "true" for n in ns))
        verify(api, 2, cid, with_image)
        assert snapshot() == before
        if upgrade:
            tap(find("返回课程详情"))
            offline.rows(files)
            print("PASS restored course file list and original hashes", flush=True)
        print("PASS", PACKAGE, flush=True)
        print("PASS restart, original course and conversation, two complete turns", flush=True)
    finally:
        adb("reverse", "--remove", port)


def control(url, token):
    with httpx.Client(base_url=url + "/api/v1/", trust_env=False, timeout=20,
                      headers={"Authorization": "Bearer " + token}) as api:
        if "--api-only" in sys.argv[1:]:
            api_test(api)
            print("PASS isolated API image and follow-up")
        else:
            exercise(api, url, token)
    return "q"


if __name__ == "__main__":
    run(0, control)
