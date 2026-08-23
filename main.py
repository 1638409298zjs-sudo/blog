"""小智随机数智能体的本地 Web 应用入口。"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import secrets
import threading
import uuid
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


ROOT = Path(__file__).resolve().parent
WEB_ROOT = ROOT / "web"
DATA_FILE = ROOT / "data" / "memory.json"
SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{8,80}$")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MemoryStore:
    """Persisted memory for ranges, generated values, and short conversation context."""

    def __init__(self, path: Path = DATA_FILE) -> None:
        self.path = path
        self.lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data = self._load()

    def _load(self) -> dict:
        try:
            with self.path.open("r", encoding="utf-8") as file:
                value = json.load(file)
            if isinstance(value, dict) and isinstance(value.get("sessions"), dict):
                return value
        except (OSError, ValueError):
            pass
        return {"version": 1, "sessions": {}}

    def _save(self) -> None:
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(self.data, file, ensure_ascii=False, indent=2)
        os.replace(temporary, self.path)

    def _session(self, session_id: str) -> dict:
        sessions = self.data["sessions"]
        if session_id not in sessions:
            sessions[session_id] = {
                "created_at": now_iso(),
                "updated_at": now_iso(),
                "ranges": {},
                "history": [],
                "messages": [],
            }
        return sessions[session_id]

    @staticmethod
    def _key(minimum: int, maximum: int) -> str:
        return f"{minimum}:{maximum}"

    def generate(self, session_id: str, minimum: int, maximum: int) -> dict:
        if maximum - minimum > 1_000_000:
            raise ValueError("范围最多支持 1,000,001 个整数")
        with self.lock:
            session = self._session(session_id)
            key = self._key(minimum, maximum)
            memory = session["ranges"].setdefault(
                key,
                {"min": minimum, "max": maximum, "used": [], "cycle": 1, "updated_at": now_iso()},
            )
            used = set(memory.get("used", []))
            numbers_in_range = maximum - minimum + 1
            if len(used) >= numbers_in_range:
                used.clear()
                memory["cycle"] = int(memory.get("cycle", 1)) + 1
            available = numbers_in_range - len(used)
            offset = secrets.randbelow(available)
            for number in range(minimum, maximum + 1):
                if number in used:
                    continue
                if offset == 0:
                    result = number
                    break
                offset -= 1
            else:  # pragma: no cover - guarded by available > 0
                raise RuntimeError("无法生成随机数")
            used.add(result)
            memory["used"] = sorted(used)
            memory["updated_at"] = now_iso()
            item = {
                "id": uuid.uuid4().hex,
                "value": result,
                "min": minimum,
                "max": maximum,
                "cycle": memory["cycle"],
                "created_at": now_iso(),
            }
            session["history"].insert(0, item)
            session["history"] = session["history"][:200]
            session["messages"].extend(
                [
                    {"role": "user", "content": f"生成 {minimum} 到 {maximum} 的随机整数", "created_at": item["created_at"]},
                    {"role": "assistant", "content": f"给定范围是：{minimum} 到 {maximum}；此次生成的随机数是：{result}", "created_at": item["created_at"]},
                ]
            )
            session["messages"] = session["messages"][-40:]
            session["updated_at"] = now_iso()
            self._save()
            return self._state_locked(session_id, session, memory, item)

    def _state_locked(self, session_id: str, session: dict, memory: dict | None = None, latest: dict | None = None) -> dict:
        ranges = list(session.get("ranges", {}).values())
        current = memory
        if current is None and ranges:
            current = max(ranges, key=lambda item: item.get("updated_at", ""))
        remaining = 0
        if current:
            remaining = current["max"] - current["min"] + 1 - len(current.get("used", []))
        return {
            "session_id": session_id,
            "current_range": current,
            "remaining": remaining,
            "total_generated": len(session.get("history", [])),
            "history": session.get("history", [])[:50],
            "messages": session.get("messages", [])[-20:],
            "latest": latest,
            "updated_at": session.get("updated_at"),
        }

    def state(self, session_id: str) -> dict:
        with self.lock:
            session = self._session(session_id)
            return self._state_locked(session_id, session)

    def reset(self, session_id: str) -> dict:
        with self.lock:
            session = self._session(session_id)
            session["ranges"] = {}
            session["history"] = []
            session["messages"] = []
            session["updated_at"] = now_iso()
            self._save()
            return self._state_locked(session_id, session)


STORE = MemoryStore()


class AppHandler(BaseHTTPRequestHandler):
    server_version = "XiaozhiRandom/1.0"

    def _send_json(self, payload: dict, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 1_000_000:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        value = json.loads(raw.decode("utf-8") or "{}")
        if not isinstance(value, dict):
            raise ValueError("请求格式错误")
        return value

    @staticmethod
    def _session_id(value: object) -> str:
        if isinstance(value, str) and SESSION_RE.fullmatch(value):
            return value
        raise ValueError("session_id 无效")

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/state":
            query = parse_qs(parsed.query)
            try:
                session_id = self._session_id(query.get("session_id", [""])[0])
                self._send_json({"ok": True, "data": STORE.state(session_id)})
            except ValueError as error:
                self._send_json({"ok": False, "error": str(error)}, HTTPStatus.BAD_REQUEST)
            return
        self._serve_static(parsed.path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path not in {"/api/generate", "/api/reset"}:
            self._send_json({"ok": False, "error": "接口不存在"}, HTTPStatus.NOT_FOUND)
            return
        try:
            body = self._body()
            session_id = self._session_id(body.get("session_id"))
            if parsed.path == "/api/reset":
                result = STORE.reset(session_id)
            else:
                minimum = int(body.get("min"))
                maximum = int(body.get("max"))
                if minimum > maximum:
                    raise ValueError("最小值不能大于最大值")
                result = STORE.generate(session_id, minimum, maximum)
            self._send_json({"ok": True, "data": result})
        except (TypeError, ValueError, json.JSONDecodeError) as error:
            self._send_json({"ok": False, "error": str(error) or "参数错误"}, HTTPStatus.BAD_REQUEST)
        except Exception:
            self._send_json({"ok": False, "error": "服务暂时不可用"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def _serve_static(self, path: str) -> None:
        relative = "index.html" if path in {"", "/"} else path.lstrip("/")
        target = (WEB_ROOT / relative).resolve()
        if WEB_ROOT.resolve() not in target.parents and target != WEB_ROOT.resolve():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        raw = target.read_bytes()
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8" if content_type.startswith("text/") else content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args: object) -> None:
        print(f"[{self.log_date_time_string()}] {format % args}")


def main() -> None:
    parser = argparse.ArgumentParser(description="启动小智随机数智能体")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), AppHandler)
    print(f"小智随机数智能体已启动：http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
