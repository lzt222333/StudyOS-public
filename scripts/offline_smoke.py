"""Disposable public CI emulator only. No account, backend or app rebuild."""
import hashlib
import io
import os
import re
import time
from collections import Counter
from pathlib import Path

from PIL import Image, ImageDraw
from scripts import preview_smoke as ui

shell, tap, find = ui.shell, ui.tap, ui.find
APP = ui.TRIAL_ID
DIGEST = "edf7f7427834e802c7ba324829a7dcfe3cd9d47e0183a73be82a8ee33d72f284"


def fixture(label, fmt):
    image = Image.new("RGB", (480, 180), "white")
    ImageDraw.Draw(image).text((20, 55), label, fill="black")
    data = io.BytesIO()
    image.save(data, format=fmt)
    return data.getvalue()


def check_storage(course, expected):
    root = "files/minimal/" + hashlib.sha256(course.encode()).hexdigest()
    paths = shell("run-as", APP, "find", root, "-type", "f").splitlines()
    actual = Counter()
    for path in paths:
        assert Path(path).parent.as_posix() == root
        name = path.split("__", 1)[1]
        assert name in dict(expected)
        actual[name, shell("run-as", APP, "sha256sum", path).split()[0]] += 1
    assert actual == Counter((n, hashlib.sha256(b).hexdigest()) for n, b in expected)


def rows(expected):
    names = Counter(n for n, _ in expected)

    def match(nodes):
        buttons = [n for n in nodes if n["package"] == APP and n["text"].endswith("›")]
        if Counter(n["text"][:-1].strip() for n in buttons) == names:
            return buttons
    return ui.wait_for("course file list", match)


def stage(name, content):
    local = Path(os.environ["RUNNER_TEMP"]) / name
    local.write_bytes(content)
    target = "/sdcard/Download/" + name
    ui.adb("push", local, target)
    assert shell("sha256sum", target).split()[0] == hashlib.sha256(content).hexdigest()
    shell("am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
          "-d", "file://" + target)
    mime = "image/png" if name.endswith(".png") else "application/pdf"
    for _ in range(60):
        listing = shell("content", "query", "--uri", "content://media/external/file",
                        "--projection", "_display_name:mime_type:relative_path")
        if any(all(field in line for field in ("_display_name=" + name, "mime_type=" + mime,
                                               "relative_path=Download/"))
               for line in listing.splitlines()):
            break
        time.sleep(.5)
    else:
        raise TimeoutError("MediaStore indexing")
    print("Indexed in Downloads", name, mime, flush=True)


def add(course, previous, name, content):
    tap(find("＋ 添加"))
    stem = Path(name).stem

    def locate(nodes):
        documents = [n for n in nodes if "documentsui" in n["package"]]
        matches = [n for n in documents if any(stem in n[k] for k in ("text", "content-desc"))]
        state.update(visible=len(documents), matching=len(matches),
                     recent=any(n["text"] == "Recent" for n in documents),
                     titles=sum(n.get("resource-id", "").endswith(":id/title") for n in documents))
        target = next((n for n in matches if n["enabled"] == "true"), None)
        if target:
            state.update(title=target.get("resource-id", "").endswith(":id/title"),
                         text=stem in target["text"], description=stem in target["content-desc"])
            return target
        # Recent can omit a document even after MediaStore indexes it.
        if state["recent"] and not matches and not state.get("drawer") and state["titles"]:
            return next((n for n in documents if n["content-desc"] in
                         ("Show roots", "Show navigation drawer", "Open navigation drawer")
                         and n["enabled"] == "true"), None)

    state = {}
    try:
        node = ui.wait_for("indexed picker document", locate)
        if not state["matching"]:
            print("Recent missing fixture", state, flush=True)
            state["drawer"] = True
            tap(node)
            tap(ui.wait_for("Downloads root", lambda ns: next(
                (n for n in ns if "documentsui" in n["package"] and n["text"] == "Downloads"
                 and n["enabled"] == "true"), None)))
            node = ui.wait_for("Downloads document", locate)
        assert state["matching"] and (state["text"] or state["description"])
        print("Picker match", state, flush=True)
        tap(node)
    except TimeoutError:
        print("Picker diagnostics", state, flush=True)
        raise
    previous.append((name, content))
    rows(previous)
    check_storage(course, previous)
    print("PASS picker, course and original bytes", course, name, len(previous), flush=True)


def open_pdf(expected):
    handlers = shell("cmd", "package", "query-activities", "--brief", "-a",
                     "android.intent.action.VIEW", "-d", "content://example/document",
                     "-t", "application/pdf")
    button = next(b for b in rows(expected) if ".pdf" in b["text"])
    tap(button)
    if "No activities found" in handlers or not handlers:
        rows(expected)
        print("No PDF viewer. Course still accessible. URI grant not verified.", flush=True)
        return
    ui.wait_for("PDF handoff", lambda ns: any(
        n["package"] not in (APP, "com.android.systemui") for n in ns))
    lines = shell("dumpsys", "activity", "activities").splitlines()
    flags = [re.search(r"flg=0x([0-9a-fA-F]+)", line) for line in lines
             if "android.intent.action.VIEW" in line and "application/pdf" in line
             and "content://" + APP + ".files" in line]
    if any(flags):
        assert all(int(m[1], 16) & 3 == 1 for m in flags if m)
        print("PASS PDF intent read flag without write")
    else:
        print("PDF handoff observed, intent flags unavailable")
    shell("input", "keyevent", "KEYCODE_BACK")
    rows(expected)


def main():
    if not __debug__ or os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Disposable CI only")
    assert shell("getprop", "ro.kernel.qemu") == "1" or shell("getprop", "ro.boot.qemu") == "1"
    assert shell("getprop", "ro.build.version.sdk") == "34"
    assert not shell("pm", "list", "packages", APP)
    ui.PACKAGE = APP
    apk = Path(os.environ["RUNNER_TEMP"]) / "trial.apk"
    assert hashlib.sha256(apk.read_bytes()).hexdigest() == DIGEST
    assert "Success" in ui.adb("install", "-t", apk)
    shell("cmd", "connectivity", "airplane-mode", "enable")
    shell("svc", "wifi", "disable")
    shell("svc", "data", "disable")
    assert shell("settings", "get", "global", "airplane_mode_on") == "1"
    # Pre-index both names before DocumentsUI first loads its Recent list.
    first = fixture("V = I R", "PDF")
    second = fixture("P = V I", "PDF")
    probability = fixture("P(heads) = 1/2", "PNG")
    stage("概率练习.png", probability)
    stage("电路讲义.pdf", first)
    ui.launch()
    tap(find("课程"))
    courses = {"电路基础": [], "概率论": []}
    for course, files in courses.items():
        tap(find(course))
        find("还没有资料")
        if course == "电路基础":
            add(course, files, "电路讲义.pdf", first)
            stage("电路讲义.pdf", second)
            add(course, files, "电路讲义.pdf", second)
        else:
            add(course, files, "概率练习.png", probability)
        tap(find("返回课程列表"))
    shell("am", "force-stop", APP)
    assert shell("settings", "get", "global", "airplane_mode_on") == "1"
    ui.launch()
    tap(find("课程"))
    for course, files in reversed(courses.items()):
        tap(find(course))
        rows(files)
        check_storage(course, files)
        print("PASS offline restart, exact visible rows and hashes", course, flush=True)
        if course == "电路基础":
            open_pdf(files)
        tap(find("返回课程列表"))
        find("我的课程")


if __name__ == "__main__":
    main()
