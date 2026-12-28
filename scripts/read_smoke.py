"""Disposable API 36 public trial. No screenshots or UI dumps retained."""
import io
import os
import re
import subprocess
import sys

from PIL import Image
from scripts import mobile_demo, preview_smoke as ui
from scripts.draft_smoke import click, course, editor, restart

# Also initialized by the spawned demo worker.
mobile_demo.ANSWER = ui.ANSWER = "板书推导（模拟）\n" + "\n".join(
    f"第{i}步 Напряжение U = {20*i} В。\n电阻保持 R = 20 Ω，按欧姆定律求电流。\n"
    f"Ток I = U / R = {i} A。代回检查，电压与电流成正比。"
    for i in range(1, 11)) + "\n核对完毕"
ui.FIRST = "FindCurrent"
ui.NEXT = "CheckUnits"
WITH_IMAGE = "--with-image" in sys.argv


def text_api(api):
    course_id = next(c["id"] for c in api.get("courses").json() if c["name"] == ui.COURSE)
    cid = None
    for i, question in enumerate((ui.FIRST, ui.NEXT), 1):
        payload = dict(course_id=course_id, client_message_id=f"text-{i}", text=question)
        if cid is not None:
            payload["conversation_id"] = cid
        api.post("conversations/turns", json=payload).raise_for_status()
        cid = ui.verify(api, i, cid, with_image=False)
    verify_text(api, cid)


def verify_text(api, cid):
    ui.verify(api, 2, cid, with_image=False)
    rows = api.get(f"conversations/{cid}/messages").raise_for_status().json()["messages"]
    assert not any(row.get("attachments") for row in rows)
    print("PASS same course thread, two text pairs, no attachments", flush=True)


def answer_nodes(nodes):
    if visible(nodes, ui.ANSWER):
        return nodes
    longest = max(nodes, key=lambda n: len(n["text"]), default=None)
    if longest:
        print("Waiting for reply: nodes, longest length, bounds, start/end markers",
              len(nodes), len(longest["text"]), bounds(longest),
              "板书推导" in longest["text"], "核对完毕" in longest["text"], flush=True)



def bounds(n):
    return tuple(map(int, re.findall(r"-?\d+", n["bounds"])))


def visible(nodes, value):
    return next((n for n in reversed(nodes) if n["text"].split() == value.split() and bounds(n)[3] > bounds(n)[1]), None)


def verify_followup(api, cid):
    ui.verify(api, 2, cid, with_image=False)
    rows = api.get(f"conversations/{cid}/messages").raise_for_status().json()["messages"]
    attachment, = rows[2]["attachments"]
    assert attachment["mime_type"] == "image/png"
    assert api.get(f"conversation-attachments/{attachment['id']}").raise_for_status().content == ui.picture()


def read(question=None):
    def frame():
        nodes = ui.wait_for("answer viewport", answer_nodes)
        reply = bounds(visible(nodes, ui.ANSWER))
        scroll = next(n for n in nodes if n["class"] == "android.widget.ScrollView")
        left, top, right, bottom = bounds(scroll)
        print("Answer bounds and viewport", reply, bounds(scroll), flush=True)
        assert 0 <= left < right <= 640 and 0 <= top < bottom <= 1440
        assert left <= reply[0] < reply[2] <= right
        for n in nodes:
            if n["class"] == "android.widget.EditText" or n["content-desc"] == "发送问题":
                assert bounds(n)[1] >= reply[3]
        return nodes, reply, top, bottom

    # The chat opens at the bottom. Walk back to the speaker, then to the editor.
    for direction in (1, -1):
        samples = set()
        for step in range(24):
            nodes, reply, top, bottom = frame()
            if direction == 1 and visible(nodes, "StudyOS") and visible(nodes, question or ui.FIRST):
                assert bounds(visible(nodes, "StudyOS"))[3] <= reply[1]
                break
            if direction == -1 and any(n["content-desc"] == "发送问题" for n in nodes):
                field = next(n for n in nodes if n["class"] == "android.widget.EditText")
                assert reply[3] <= bounds(field)[1] < bottom
                assert len(samples) >= 2
                print("PASS answer start, complete text, distinct interior views and editor", len(samples), flush=True)
                return
            if direction == -1 and reply[1] <= top and reply[3] >= bottom:
                raw = subprocess.check_output(["adb", "-s", "emulator-5554", "exec-out",
                                               "screencap", "-p"], timeout=20)
                crop = Image.open(io.BytesIO(raw)).convert("L").crop((100, top+100, 540, bottom-100))
                assert crop.getextrema()[1] - crop.getextrema()[0] > 50
                samples.add(crop.resize((32, 48)).tobytes())
            mid, delta = (top + bottom)//2, direction * (bottom - top)//3
            ui.shell("input", "swipe", 320, mid-delta, 320, mid+delta, 950)
        else:
            raise AssertionError("answer edge not reached")


def send_followup():
    def inspect(nodes):
        field = visible([n for n in nodes if n["class"] == "android.widget.EditText"], ui.NEXT)
        scroll = next((n for n in nodes if n["class"] == "android.widget.ScrollView"), None)
        if not field or not scroll:
            return None
        send = next((n for n in nodes if n["content-desc"] == "发送问题"), None)
        print("Follow-up editor, viewport, send bounds/enabled, reconnect:",
              bounds(field), bounds(scroll), (bounds(send), send["enabled"]) if send else None,
              any(n["content-desc"] == "连接服务器" for n in nodes), flush=True)
        print("Editor focused/enabled, arrow count:", field["focused"], field["enabled"],
              sum(n["text"] == "↑" for n in nodes), flush=True)
        return scroll, send

    scroll, send = ui.wait_for("follow-up geometry", inspect)
    if send is None or bounds(send)[3] - bounds(send)[1] < 96:
        # Bring the tools below the editor into view without tapping a hidden control.
        _, top, _, bottom = bounds(scroll)
        mid = (top + bottom) // 2
        ui.shell("input", "swipe", 320, mid, 320, mid - (bottom - top)//3, 650)
        scroll, send = ui.wait_for("after scroll", inspect)
    assert send is not None and send["enabled"] == "true"
    x, y, r, b = bounds(send)
    assert b - y >= 96  # 48dp minimum height at 320dpi
    assert 0 <= x < r <= 640 and bounds(scroll)[1] <= y < b <= bounds(scroll)[3]
    ui.tap(send)


def exercise(api, url, token):
    assert ui.TRIAL and __debug__ and os.environ.get("GITHUB_ACTIONS") == "true"
    assert ui.shell("getprop", "ro.kernel.qemu") == "1" or ui.shell("getprop", "ro.boot.qemu") == "1"
    assert ui.shell("getprop", "ro.build.version.sdk") == "36"
    assert not ui.shell("pm", "list", "packages", ui.PACKAGE)
    assert "Success" in ui.adb("install", "-t", "android/app/build/outputs/apk/debug/app-debug.apk")
    if WITH_IMAGE:
        from scripts.offline_smoke import stage
        stage(ui.BOARD, ui.picture())
    port = "tcp:" + url.rsplit(":", 1)[1]
    ui.adb("reverse", "--no-rebind", port, port)
    try:
        ui.launch()
        click("设置")
        ui.enter(url)
        ui.enter(token, 1)
        click("连接")
        ui.wait_for("connected", lambda ns: any(n["content-desc"] == "发送问题" for n in ns))
        ui.shell("wm size 640x1440")
        ui.shell("wm density 320")
        ui.shell("settings put system font_scale 1.3")
        assert ui.shell("wm size").endswith("640x1440") and ui.shell("wm density").endswith("320")
        assert float(ui.shell("settings get system font_scale")) == 1.3
        print("PASS API 36 640x1440 320dpi 320dp font 1.3 hardware keyboard", flush=True)
        restart("")
        course(ui.COURSE, "")
        ui.enter(ui.FIRST)
        editor(ui.FIRST)
        # DocumentsUI can survive force-stop of its caller. Finish text first.
        assert api.get("conversations").json() == []
        send = ui.find("发送问题")
        x, y, r, b = bounds(send)
        assert 0 <= x < r <= 640 and 0 <= y < b <= 1440
        print("PASS text send bounds", bounds(send), flush=True)
        ui.tap(send)
        ui.wait_for("answer received", answer_nodes)
        cid = ui.verify(api, 1, with_image=False)
        print("PASS manual text send, one pair", flush=True)
        read()
        restart("")
        ui.tap(ui.find("继续学习 · " + ui.COURSE, True))
        read()
        ui.verify(api, 1, cid, with_image=False)
        print("PASS text force-stop, same course and thread", flush=True)
        ui.enter(ui.NEXT)
        editor(ui.NEXT)
        if not WITH_IMAGE:
            ui.verify(api, 1, cid, with_image=False)
            send_followup()
            ui.wait_for("text follow-up", lambda ns: visible(ns, ui.ANSWER)
                        and any(n["content-desc"] == "添加图片" and n["enabled"] == "true" for n in ns))
            verify_text(api, cid)
            return
        ui.pick_download(ui.BOARD, "添加图片", (8, 112, 632, 1320))
        ui.find("移除 ", True)
        editor(ui.NEXT)
        ui.verify(api, 1, cid, with_image=False)
        click("发送问题")
        ui.wait_for("image answer", lambda ns: visible(ns, ui.ANSWER)
                    and any(n["content-desc"] == "添加图片" and n["enabled"] == "true" for n in ns))
        verify_followup(api, cid)
        read(ui.NEXT)
        restart("")
        ui.tap(ui.find("继续学习 · " + ui.COURSE, True))
        read(ui.NEXT)
        verify_followup(api, cid)
        print("PASS image follow-up, exact PNG and restored thread", flush=True)
    finally:
        ui.adb("reverse", "--remove", port)


if __name__ == "__main__":
    ui.exercise = exercise
    if "--api-only" in sys.argv and not WITH_IMAGE:
        import httpx
        def check(url, token):
            with httpx.Client(base_url=url + "/api/v1/", trust_env=False,
                              headers={"Authorization": "Bearer " + token}) as api:
                text_api(api)
            return "q"
        mobile_demo.run(0, check)
    else:
        mobile_demo.run(0, ui.control)
