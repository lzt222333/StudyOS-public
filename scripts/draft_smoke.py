"""Isolated API 34 trial only. Exercise process loss through the real editors."""
import re
import time
import httpx
from scripts import preview_smoke as ui


def click(label):
    ui.tap(ui.find(label))


def editor(expected):
    def matches(nodes):
        return next((n for n in nodes if n["class"] == "android.widget.EditText"
                     and n["enabled"] == "true" and n["text"] in ({expected} if expected else {"", "告诉我你想学什么…"})), None)
    return ui.wait_for("draft content", matches)


def course(name, expected):
    click("课程")
    click(name)
    click("继续学习")
    editor(expected)


def restart(home="HomeDraft"):
    ui.shell("am", "force-stop", ui.PACKAGE)
    assert not ui.shell("pidof " + ui.PACKAGE + " || true")
    ui.launch()
    ui.wait_for("connected", lambda ns: any(n["content-desc"] == "发送问题" for n in ns))
    editor(home)


def exercise(api, url, token):
    ui.launch()
    click("设置")
    ui.enter(url)
    ui.enter(token, 1)
    click("连接")
    ui.wait_for("connected", lambda ns: any(n["content-desc"] == "发送问题" for n in ns))
    ui.enter("HomeDraft")
    course(ui.COURSE, "")
    ui.enter(ui.FIRST)
    click("发送问题")
    ui.find("流程演示", True)
    cid = ui.verify(api, 1, with_image=False)
    ui.enter(ui.NEXT)
    course("概率论", "")
    ui.enter("Beta")
    editor("Beta")
    restart()
    course(ui.COURSE, ui.NEXT)
    course("概率论", "Beta")
    ui.verify(api, 1, cid, with_image=False)
    print("PASS home, original session and second course restored without sending", flush=True)
    ui.tap(editor("Beta"))
    ui.shell("input", "keyevent", "KEYCODE_MOVE_END", *["KEYCODE_DEL"] * 4)
    editor("")
    course(ui.COURSE, ui.NEXT)
    click("发送问题")
    editor("")
    ui.verify(api, 2, cid, with_image=False)
    restart()
    course("概率论", "")
    course(ui.COURSE, "")
    ui.verify(api, 2, cid, with_image=False)
    print("PASS manual follow-up, sent and erased drafts absent after second restart", flush=True)


def seed(api):
    course_id = next(c["id"] for c in api.get("courses").json() if c["name"] == ui.COURSE)
    api.post("conversations/turns", json=dict(course_id=course_id, text=ui.FIRST,
             client_message_id="seed")).raise_for_status()
    return course_id, ui.verify(api, 1, with_image=False)


def change_address(old, new):
    field = ui.wait_for("original address", lambda ns: next(
        (n for n in ns if n["class"] == "android.widget.EditText" and n["text"] == old), None))
    ui.tap(field)
    ui.shell("input", "keyevent", "KEYCODE_MOVE_END", *["KEYCODE_DEL"] * len(old))
    ui.shell("input", "text", new)


def switch(old, new, token):
    click("设置")
    change_address(old, new)
    ui.enter(token, 1)
    click("连接")
    ui.find("今天想学什么？")
    editor("")
    # Only a count crosses adb. A missing preferences file must fail the check.
    assert ui.shell("run-as " + ui.PACKAGE +
                    " grep -c draft_ shared_prefs/studyos_server.xml || true") == "0"


def isolation(api, url, token, other_url, other_token):
    with httpx.Client(base_url=other_url + "/api/v1/", trust_env=False, timeout=20,
                      headers={"Authorization": "Bearer " + other_token}) as other:
        course_id, cid = seed(other)
        assert course_id == next(c["id"] for c in api.get("courses").json() if c["name"] == ui.COURSE)
        ui.verify(api, 2, cid, with_image=False)
        port = "tcp:" + other_url.rsplit(":", 1)[1]
        ui.adb("reverse", "--no-rebind", port, port)
        try:
            ui.tap(editor(""))
            x, y, r, b = map(int, re.findall(r"\d+", ui.find("设置")["bounds"]))
            # Bound entry-to-settings timing including input command startup, not server latency.
            start = time.monotonic()
            ui.shell(f"input text Alpha && input tap {(x+r)//2} {(y+b)//2}")
            elapsed = time.monotonic() - start
            print("Entry and settings tap under 300 ms:", elapsed < .3, flush=True)
            ui.enter("Invalid", 1)
            change_address(url, other_url)
            click("连接")
            ui.find("首次连接或更换地址时请填写访问 Token")
            ui.enter("Invalid", 1)
            click("连接")
            ui.find("认证失败，请核对该服务器的访问 Token 后重试。")
            click("取消")
            editor("Alpha")
            restart()
            course(ui.COURSE, "Alpha")
            print("PASS changed address required credentials and failed auth preserved A", flush=True)
            switch(url, other_url, other_token)
            course(ui.COURSE, "")
            ui.enter("Bravo")
            editor("Bravo")
            restart("")
            course(ui.COURSE, "Bravo")
            switch(other_url, url, token)
            restart("")
            course(ui.COURSE, "")
            ui.verify(api, 2, cid, with_image=False)
            ui.verify(other, 1, cid, with_image=False)
            print("PASS matching IDs, A/B/A purge, independent recovery and unchanged turns", flush=True)
        finally:
            ui.adb("reverse", "--remove", port)
    return "q"


def control(url, token):
    port = "tcp:" + url.rsplit(":", 1)[1]
    ui.adb("reverse", "--no-rebind", port, port)
    try:
        with httpx.Client(base_url=url + "/api/v1/", trust_env=False, timeout=20,
                          headers={"Authorization": "Bearer " + token}) as api:
            exercise(api, url, token)
            ui.run(0, lambda b, t: isolation(api, url, token, b, t))
    finally:
        ui.adb("reverse", "--remove", port)
    return "q"


if __name__ == "__main__":
    assert ui.TRIAL and "Success" in ui.adb("install", "android/app/build/outputs/apk/debug/app-debug.apk")
    ui.run(0, control)
