"""Isolated API 34 trial only. Exercise process loss through the real editors."""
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


def restart():
    ui.shell("am", "force-stop", ui.PACKAGE)
    assert not ui.shell("pidof " + ui.PACKAGE + " || true")
    ui.launch()
    ui.wait_for("connected", lambda ns: any(n["content-desc"] == "发送问题" for n in ns))
    editor("HomeDraft")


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


def control(url, token):
    port = "tcp:" + url.rsplit(":", 1)[1]
    ui.adb("reverse", "--no-rebind", port, port)
    try:
        with httpx.Client(base_url=url + "/api/v1/", trust_env=False, timeout=20,
                          headers={"Authorization": "Bearer " + token}) as api:
            exercise(api, url, token)
    finally:
        ui.adb("reverse", "--remove", port)
    return "q"


if __name__ == "__main__":
    assert ui.TRIAL and "Success" in ui.adb("install", "android/app/build/outputs/apk/debug/app-debug.apk")
    ui.run(0, control)
