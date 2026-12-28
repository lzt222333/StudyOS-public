"""Disposable loopback gateway for the public trial. Never log input or headers."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
import threading

import httpx

from scripts.draft_smoke import click, editor, restart, course, switch, ui


@contextmanager
def gateway(url):
    assert url.startswith("http://127.0.0.1:")
    ids = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def handle_request(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            turn = self.path == "/api/v1/conversations/turns"
            if turn:
                ids.append(json.loads(body)["client_message_id"])
                if len(ids) in (1, 6, 10, 14, 16):
                    self.send_error(503)
                    return
            assert self.path.startswith("/api/v1/")
            with httpx.Client(trust_env=False, timeout=20) as client:
                result = client.request(self.command, url + self.path, content=body, headers={
                    "Authorization": self.headers["Authorization"], "Content-Type": "application/json"})
            if turn and len(ids) in (3, 4, 8, 12) and result.is_success:
                # FastAPI committed. Discard its answer and report a gateway failure.
                self.send_error(502)
                return
            self.send_response(result.status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(result.content)))
            self.end_headers()
            self.wfile.write(result.content)

        do_GET = do_POST = handle_request

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", ids
        finally:
            server.shutdown()
            thread.join()


def pending(question):
    ui.find("重试上一条消息")
    ui.find(question)


FOLLOW = "AfterRecovery"


def history(api, cid, turns):
    ui.verify(api, turns, cid, with_image=False)
    rows = api.get(f"conversations/{cid}/messages").raise_for_status().json()["messages"]
    if turns == 3:
        assert rows[-2]["role"] == "user" and rows[-2]["content"] == FOLLOW
        assert rows[-1]["role"] == "assistant" and ui.ANSWER in rows[-1]["content"]
    keys = [row["id"] for row in rows]
    assert len(set(keys)) == 2 * turns
    return keys


def clean_editor():
    editor("")
    # Check only a count, never dump encrypted preferences or UI contents.
    assert ui.shell("run-as " + ui.PACKAGE +
                    " grep -c draft_ shared_prefs/studyos_server.xml || true") == "0"


def android(api, address, token, ids):
    ui.launch()
    click("设置")
    ui.enter(address)
    ui.enter(token, 1)
    click("连接")
    ui.wait_for("connected", lambda ns: any(n["content-desc"] == "发送问题" for n in ns))
    course(ui.COURSE, "")
    ui.enter(ui.FIRST)
    click("发送问题")
    pending(ui.FIRST)
    assert len(ids) == 1 and not api.get("conversations").raise_for_status().json()
    restart("")
    for label in ("课程", ui.COURSE, "继续学习"):
        click(label)
    pending(ui.FIRST)
    assert len(ids) == 1
    click("重试上一条消息")
    editor("")
    cid = ui.verify(api, 1, with_image=False)
    assert len(ids) == 2 and ids[0] == ids[1]
    print("PASS pre-forward 503, restart, manual retry with original ID", flush=True)
    ui.enter(ui.NEXT)
    click("发送问题")
    pending(ui.NEXT)
    committed = history(api, cid, 2)
    assert len(ids) == 3
    restart("")
    course(ui.COURSE, "")
    clean_editor()
    nodes = ui.wait_for("recovered turn", lambda ns: ns if any(
        n["text"] == ui.NEXT for n in ns) else None)
    labels = [n["text"] for n in nodes]
    assert labels.count(ui.NEXT) == 1 and "重试上一条消息" not in labels
    assert sum("流程演示" in label for label in labels[labels.index(ui.NEXT)+1:]) == 1
    assert history(api, cid, 2) == committed and len(ids) == 3
    print("PASS post-commit 502, force-stop before retry, four unchanged messages and no replay", flush=True)

    # Keep the previous in-process retry case on the explicit follow-up.
    ui.enter(FOLLOW)
    click("发送问题")
    pending(FOLLOW)
    final = history(api, cid, 3)
    assert final[:4] == committed and len(ids) == 4
    click("重试上一条消息")
    clean_editor()
    restart("")
    course(ui.COURSE, "")
    clean_editor()
    assert history(api, cid, 3) == final
    print("PASS follow-up retry and restart, six stable messages and no stale draft", flush=True)


HOME = "HomeQuestion"
MORE = "HomeFollow"
RESUME = "继续上次对话"


def no_resume():
    nodes = ui.wait_for("normal home", lambda ns: ns if any(
        n["content-desc"] == "发送问题" for n in ns) else None)
    assert all(RESUME not in (n["text"], n["content-desc"]) for n in nodes)


def snapshot(api):
    rows = api.get("conversations").raise_for_status().json()
    return {row["id"]: (row["course_id"], api.get(
        f"conversations/{row['id']}/messages").raise_for_status().json()["messages"])
        for row in rows}


def check_home(api, ids, client=None):
    # Two identical new questions must not select each other's conversation.
    before = snapshot(api)
    assert len(before) == 1
    for number, error in enumerate((503, 502)):
        data = dict(text=HOME, client_message_id=f"home-{number}")
        if client:
            assert client.post("conversations/turns", json=data).status_code == error
        else:
            click("首页")
            no_resume()
            ui.enter(HOME)
            click("发送问题")
            pending(HOME)
        uncertain = snapshot(api)
        assert len(uncertain) == len(before) + int(error == 502)
        if client:
            client.post("conversations/turns", json=data).raise_for_status()
        else:
            restart(HOME)
            assert len(ids) == 6 + number * 2
            click("发送问题")
            clean_editor()
            ui.find("流程演示", True)
        after = snapshot(api)
        assert all(after[k] == before[k] for k in before)
        if error == 502:
            assert after == uncertain
        cid, = after.keys() - before.keys()
        course_id, messages = after[cid]
        assert course_id is None and len(messages) == 2
        assert messages[0]["content"] == HOME and ui.ANSWER in messages[1]["content"]
        before = after
        print("PASS home manual recovery", error, flush=True)
    for number, (question, error) in enumerate(((MORE, 503), ("LostAnswer", 502))):
        data = dict(text=question, conversation_id=cid, client_message_id=f"follow-{number}")
        if client:
            assert client.post("conversations/turns", json=data).status_code == error
        else:
            ui.enter(question)
            click("发送问题")
            pending(question)
            restart("")
            click(RESUME)
        if error == 503:
            if not client:
                pending(question)
            assert len(ids) == 10 and snapshot(api) == before
            if client:
                client.post("conversations/turns", json=data).raise_for_status()
            else:
                click("重试上一条消息")
                clean_editor()
            assert len(ids) == 11 and ids[9] == ids[10]
        elif not client:
            clean_editor()
            nodes = ui.wait_for("answered follow-up", lambda ns: ns if any(
                n["text"] == question for n in ns) else None)
            labels = [n["text"] for n in nodes]
            assert labels.count(question) == 1 and "重试上一条消息" not in labels
            assert sum("流程演示" in v for v in labels[labels.index(question)+1:]) == 1
            restart("")
            no_resume()
            clean_editor()
        print("PASS home follow-up", error, flush=True)
    final = snapshot(api)
    assert final.keys() == before.keys() and all(final[k] == before[k] for k in before if k != cid)
    assert final[cid][1][:2] == messages and len(final[cid][1]) == 6
    assert final[cid][1][2]["content"] == MORE and ui.ANSWER in final[cid][1][3]["content"]
    assert final[cid][1][4]["client_message_id"] == ids[11]
    assert final[cid][1][5]["reply_to_message_id"] == final[cid][1][4]["id"]
    assert len(ids) == 12 and len(set(ids)) == 7 and all(ids)
    assert ids[5] == ids[6] and ids[7] == ids[8]
    print("PASS separate home sessions, original IDs, explicit follow-up, unchanged course", flush=True)


def check_clear(api, address, token, ids):
    def open_chat(question):
        ui.enter(question)
        click("发送问题")
        clean_editor()
        ui.find("流程演示", True)
        return snapshot(api)

    before = open_chat("DiscardOpening")
    ui.enter("DiscardFollow")
    click("发送问题")
    pending("DiscardFollow")
    restart("")
    click(RESUME)
    pending("DiscardFollow")
    click("放弃重试")
    clean_editor()
    restart("")
    no_resume()
    clean_editor()
    assert len(ids) == 14 and snapshot(api) == before

    # A second failure must be recoverable, then cleared by a successful switch.
    before = open_chat("SwitchOpening")
    ui.enter("SwitchFollow")
    click("发送问题")
    pending("SwitchFollow")
    restart("")
    ui.find(RESUME)

    def other(url, credential):
        port = "tcp:" + url.rsplit(":", 1)[1]
        ui.adb("reverse", "--no-rebind", port, port)
        try:
            switch(address, url, credential)
            no_resume()
            switch(url, address, token)
            restart("")
            clean_editor()
            no_resume()
        finally:
            ui.adb("reverse", "--remove", port)
        return "q"

    ui.run(0, other)
    assert len(ids) == 16 and snapshot(api) == before
    print("PASS discard and A/B/A clear without additional turns", flush=True)


def control(url, token):
    with gateway(url) as (address, ids), httpx.Client(base_url=url + "/api/v1/", trust_env=False,
            headers={"Authorization": "Bearer " + token}) as api:
        if "--api-only" in sys.argv:
            with httpx.Client(base_url=address + "/api/v1/", trust_env=False,
                              headers={"Authorization": "Bearer " + token}) as client:
                course_id = next(c["id"] for c in client.get("courses").json() if c["name"] == ui.COURSE)
                cid = None
                for i, (text, error) in enumerate([(ui.FIRST, 503), (ui.NEXT, 502), (FOLLOW, 502)]):
                    data = dict(text=text, course_id=course_id, conversation_id=cid,
                                client_message_id=f"synthetic-{i}")
                    assert client.post("conversations/turns", json=data).status_code == error
                    if i == 1:
                        committed = history(api, cid, 2)
                        continue
                    elif i == 2:
                        final = history(api, cid, 3)
                        assert final[:4] == committed
                    else:
                        assert not api.get("conversations").json()
                    client.post("conversations/turns", json=data).raise_for_status()
                    if not i:
                        cid = ui.verify(api, 1, with_image=False)
                    else:
                        assert history(api, cid, 3) == final
                check_home(api, ids, client)
        else:
            port = "tcp:" + address.rsplit(":", 1)[1]
            ui.adb("reverse", "--no-rebind", port, port)
            try:
                android(api, address, token, ids)
                check_home(api, ids)
                check_clear(api, address, token, ids)
            finally:
                ui.adb("reverse", "--remove", port)
        assert len(set(ids[:5])) == 3
        assert ids[0] == ids[1] and ids[3] == ids[4]
        print("PASS retry sequence, attempts:", len(ids), flush=True)
    return "q"


if __name__ == "__main__":
    assert ui.TRIAL
    if "--api-only" not in sys.argv:
        assert "Success" in ui.adb("install", "android/app/build/outputs/apk/debug/app-debug.apk")
    ui.run(0, control)
