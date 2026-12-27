"""Disposable loopback gateway for the public trial. Never log input or headers."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
import threading

import httpx

from scripts.draft_smoke import click, editor, restart, course, ui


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
                if len(ids) == 1:
                    self.send_error(503)
                    return
            assert self.path.startswith("/api/v1/")
            with httpx.Client(trust_env=False, timeout=20) as client:
                result = client.request(self.command, url + self.path, content=body, headers={
                    "Authorization": self.headers["Authorization"], "Content-Type": "application/json"})
            if turn and len(ids) == 3 and result.is_success:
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
    ui.verify(api, 2, cid, with_image=False)
    assert len(ids) == 3
    click("重试上一条消息")
    editor("")
    restart("")
    course(ui.COURSE, "")
    ui.verify(api, 2, cid, with_image=False)
    print("PASS post-commit 502, manual retry, empty editor on restart", flush=True)


def control(url, token):
    with gateway(url) as (address, ids), httpx.Client(base_url=url + "/api/v1/", trust_env=False,
            headers={"Authorization": "Bearer " + token}) as api:
        if "--api-only" in sys.argv:
            with httpx.Client(base_url=address + "/api/v1/", trust_env=False,
                              headers={"Authorization": "Bearer " + token}) as client:
                course_id = next(c["id"] for c in client.get("courses").json() if c["name"] == ui.COURSE)
                cid = None
                for i, (text, error) in enumerate([(ui.FIRST, 503), (ui.NEXT, 502)]):
                    data = dict(text=text, course_id=course_id, conversation_id=cid,
                                client_message_id=f"synthetic-{i}")
                    assert client.post("conversations/turns", json=data).status_code == error
                    if i:
                        ui.verify(api, 2, cid, with_image=False)
                    else:
                        assert not api.get("conversations").json()
                    client.post("conversations/turns", json=data).raise_for_status()
                    cid = ui.verify(api, i+1, cid, with_image=False)
        else:
            port = "tcp:" + address.rsplit(":", 1)[1]
            ui.adb("reverse", "--no-rebind", port, port)
            try:
                android(api, address, token, ids)
            finally:
                ui.adb("reverse", "--remove", port)
        assert len(ids) == 4 and ids[0] == ids[1] != ids[2] == ids[3] and all(ids)
        print("PASS two distinct IDs, four attempts, two turns", flush=True)
    return "q"


if __name__ == "__main__":
    assert ui.TRIAL
    if "--api-only" not in sys.argv:
        assert "Success" in ui.adb("install", "android/app/build/outputs/apk/debug/app-debug.apk")
    ui.run(0, control)
