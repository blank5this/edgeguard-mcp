"""Single-user loopback demo. Only the fixed Mock patrol can be executed."""
import asyncio
import gc
import json
import re
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from run_eval import ROUTE, s, setup, token

PAGE = Path(__file__).with_name("panel.html").read_bytes()
HOST = "127.0.0.1:8765"


class Session:
    def __init__(self, db):
        self.db = db
        self.reset()

    def reset(self):
        setup(self.db, 2, 1)
        self.pending = self.task = None
        self.events = ["模拟器就绪 · B 点将连续失败两次"]

    async def handle(self, action):
        state = s.runtime.get_task(self.task) if self.task else None
        status = state["status"] if state else ("WAITING" if self.pending else "READY")
        if action == "request" and status == "READY":
            self.pending = token(await s.request_patrol(ROUTE))
            self.events.append("L2 拦截 · 等待人工确认，尚未创建任务")
        elif action == "confirm" and status == "WAITING":
            reply = await s.confirm_action(self.pending)
            self.pending = None
            match = re.search(r"task_id='([^']+)'", reply)
            if match:
                self.task = match[1]
                self.events.append("人工确认 · 启动 " + self.task)
            else:
                self.events.append(reply)
        elif action == "resume" and status == "PAUSED":
            self.events.append(await s.resume_patrol_task(self.task))
        elif action == "reset" and status == "COMPLETED":
            self.reset()
        if action:
            await asyncio.sleep(0)
            return await self.handle("")
        return dict(status=status, done=state["completed_steps"] if state else 0,
                    error=state["last_error"] if state else None,
                    moves=[chr(64 + int(x)) for x, y in s.driver.moves], events=self.events)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.reply("")

    def do_POST(self):
        if self.headers.get("Origin") != "http://" + HOST:
            return self.send_error(403)
        self.reply(self.path[1:])

    def reply(self, action):
        if self.headers.get("Host") != HOST:
            return self.send_error(403)
        if self.path == "/":
            body, mime = PAGE, "text/html"
        elif self.path == "/state" or action in ("request", "confirm", "resume", "reset"):
            result = asyncio.run_coroutine_threadsafe(self.server.session.handle(action),
                                                      self.server.loop).result(5)
            body, mime = json.dumps(result).encode(), "application/json"
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)


async def main():
    with HTTPServer(("127.0.0.1", 8765), Handler) as web:
        web.session = Session(db)
        web.loop = asyncio.get_running_loop()
        threading.Thread(target=web.serve_forever, daemon=True).start()
        print("http://" + HOST, flush=True)
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.to_thread(web.shutdown)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp)/"demo.db"
        try:
            asyncio.run(main())
        except KeyboardInterrupt:
            pass
        finally:
            gc.collect()
