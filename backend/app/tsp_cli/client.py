"""HTTP transport shared by the workbench CLI; never opens the data repository."""
from __future__ import annotations

import getpass
import ipaddress
import json
import os
import re
import sys
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote, urlsplit

import httpx


class CliError(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def json_text(value, *, compact=False):
    return json.dumps(value, ensure_ascii=False, indent=None if compact else 2)


def safe_base(value: str, credentials: bool) -> str:
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        _ = parsed.port
    except ValueError as exc:
        raise CliError("服务地址无效", 2) from exc
    if (parsed.scheme not in ("http", "https") or not host or parsed.username
            or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/")):
        raise CliError("服务地址须为 HTTP(S) 根地址，不含凭据、路径或查询参数", 2)
    local = host == "localhost"
    try:
        local = local or ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    if credentials and parsed.scheme != "https" and not local:
        raise CliError("凭据仅允许通过 HTTPS 或本机回环 HTTP 发送；远程请使用 SSH 隧道", 2)
    return value.rstrip("/")


def password():
    value = os.environ.get("TSP_PASSWORD")
    if value:
        return value
    if not sys.stdin.isatty():
        raise CliError("无交互终端，请通过环境变量 TSP_PASSWORD 提供密码", 2)
    return getpass.getpass("工作台访问密码：")


def path_for(template: str, values: dict[str, str]) -> str:
    if not (template == "/health" or template.startswith("/api/")):
        raise CliError("仅允许工作台 API 路径", 2)
    if any(x in template for x in ("?", "#", "\\", "%", "//")):
        raise CliError("API 路径必须使用契约中的模板；查询参数请单独提供", 2)
    keys = set(re.findall(r"\{([^{}]+)\}", template))
    if keys != set(values):
        raise CliError(f"路径参数应为 {sorted(keys)}，实际 {sorted(values)}", 2)
    for name, value in values.items():
        if not value or "/" in value or "\\" in value or value in (".", "..") or "%" in value:
            raise CliError(f"路径参数 {name} 不是合法单段标识", 2)
        template = template.replace("{" + name + "}", quote(value, safe=""))
    if any(part in (".", "..") for part in template.split("/")):
        raise CliError("非法路径", 2)
    return template


class Workbench:
    def __init__(self, base, *, token="", session=False, timeout=300.0, transport=None):
        self.session = session
        self.token = "" if session else token
        self.logged_in = False
        self.client = httpx.Client(
            base_url=safe_base(base, bool(self.token or session)),
            headers={"Authorization": f"Bearer {self.token}"} if self.token else {},
            timeout=httpx.Timeout(timeout, connect=min(timeout, 15)),
            follow_redirects=False, trust_env=False, transport=transport,
        )

    def __enter__(self):
        return self

    def __exit__(self, *_):
        try:
            if self.logged_in:
                self.json("POST", "/api/auth/logout")
        except (CliError, httpx.HTTPError) as exc:
            print(f"注销会话失败：{exc}", file=sys.stderr)
        finally:
            self.client.close()

    def check(self, response):
        if 200 <= response.status_code < 300:
            return
        raw = response.read()
        try:
            value = json.loads(raw)
            detail = value.get("detail", value) if isinstance(value, dict) else value
        except (ValueError, UnicodeError):
            detail = "服务返回非 JSON 错误"
        # Validation errors may echo passwords/keys/other request data. Retain location
        # and error type, without echoing the supplied value or full request.
        if isinstance(detail, list):
            detail = [{k: item[k] for k in ("loc", "msg", "type") if k in item}
                      for item in detail if isinstance(item, dict)]
        status = response.status_code
        if status == 401:
            hint = "；检查 TSP_TOKEN 或 --session 密码"
        elif status == 403:
            hint = "；检查服务端 scope、管理会话及数据源权限"
        elif status == 429:
            hint = f"；Retry-After={response.headers.get('Retry-After', '未提供')}"
        else:
            hint = ""
        raise CliError(f"HTTP {status}: {json_text(detail, compact=True)}{hint}", 3 if status in (401, 403) else 1)

    def json(self, method, path, **kwargs):
        response = self.client.request(method, path, **kwargs)
        self.check(response)
        if response.status_code == 204:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise CliError("服务未返回 JSON，请核对服务地址及接口版本") from exc

    def authenticate(self):
        if self.token or self.logged_in:
            return
        if not self.session:
            raise CliError("请配置 TSP_TOKEN，或显式使用 --session 登录管理会话", 3)
        status = self.json("GET", "/api/auth/status")
        if not status.get("configured"):
            raise CliError("尚未设置访问密码，请先运行 tsp init", 3)
        result = self.json("POST", "/api/auth/login", json={"password": password()})
        if not result.get("authenticated") or not self.client.cookies.get("tf_session"):
            raise CliError("登录未取得有效会话", 3)
        self.logged_in = True

    def schema(self):
        # Tier A is deliberately narrower; full schema is for explicit session mode.
        path = "/openapi.json" if self.session else "/api/openapi.json?tier=a"
        result = self.json("GET", path)
        if not isinstance(result, dict) or not isinstance(result.get("paths"), dict):
            raise CliError("服务未返回有效 OpenAPI 契约")
        return result

    def operation(self, method, template):
        spec = self.schema()
        op = spec["paths"].get(template, {}).get(method.lower())
        if not isinstance(op, dict):
            raise CliError(f"当前接口契约没有 {method} {template}；检查版本或使用显式 --session", 2)
        return op, spec

    def decision(self, event):
        label = event.get("label") or event.get("name") or "继续工具调用"
        risk = event.get("risk", "")
        approve = False
        if sys.stdin.isatty():
            print(f"\nAI 请求确认：{label} {risk}", file=sys.stderr)
            print("仅本次批准？[y/N] ", end="", file=sys.stderr, flush=True)
            approve = sys.stdin.readline().strip().lower() == "y"
        else:
            print(f"非交互模式已拒绝 AI 动作：{label}", file=sys.stderr)
        call_id = path_for("/api/custom/assistant/actions/{id}/decision", {"id": event["call_id"]})
        self.json("POST", call_id, json={"approve": approve})


def sse_events(lines):
    fields = {}
    data = []
    for line in lines:
        if not line:
            if data:
                payload = "\n".join(data)
                with suppress(ValueError):
                    payload = json.loads(payload)
                yield {**fields, "data": payload}
            fields, data = {}, []
        elif not line.startswith(":"):
            key, _, value = line.partition(":")
            value = value.removeprefix(" ")
            if key == "data":
                data.append(value)
            elif key in ("event", "id", "retry"):
                fields[key] = value
    if data:
        raise CliError("SSE 响应在事件结束前中断")


@contextmanager
def output_sink(path, overwrite=False):
    if not path:
        yield None
        return
    target = Path(path)
    if target.exists() and not overwrite:
        raise CliError("输出文件已存在，使用 --overwrite 明确覆盖", 2)
    temporary = None
    try:
        with NamedTemporaryFile(dir=target.parent, prefix=".tsp-", delete=False) as file:
            temporary = Path(file.name)
            yield file
        if overwrite:
            os.replace(temporary, target)
        else:
            os.link(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def emit(text, sink=None):
    if sink is None:
        sys.stdout.write(text)
        sys.stdout.flush()
    else:
        sink.write(text.encode("utf-8"))


def consume(wb, response, *, fmt="text", sink=None, expect_done=False, terminal_kind="done"):
    wb.check(response)
    media = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if media in ("application/x-ndjson", "application/ndjson", "text/event-stream"):
        if media == "text/event-stream":
            events = sse_events(response.iter_lines())
        else:
            events = (json.loads(line) for line in response.iter_lines() if line.strip())
        done = False
        error = None
        content = []
        context = {}
        for event in events:
            if not isinstance(event, dict):
                raise CliError("流式事件必须是 JSON 对象")
            kind = event.get("type") or event.get("event")
            payload = event.get("data", event)
            if kind in ("action_confirm", "rounds_confirm"):
                wb.decision(event)
            if kind in ("error", "failed", "cancelled") or (
                isinstance(payload, dict) and payload.get("type") == "error"
            ):
                error = payload.get("message", payload) if isinstance(payload, dict) else payload
            if kind == terminal_kind:
                done = True
            if kind == "delta":
                content.append(event.get("content", ""))
            if kind == "assistant_context":
                context = {k: event[k] for k in ("reasoning_content", "reasoning_context") if event.get(k) is not None}
            if fmt == "json":
                emit(json_text(event, compact=True) + "\n", sink)
            elif kind == "delta":
                emit(event.get("content", ""), sink)
            elif kind == terminal_kind and (media == "text/event-stream" or kind != "done"):
                emit(json_text(payload) + "\n", sink)
            elif kind not in ("ping", "done", "assistant_context"):
                if expect_done:
                    print(json_text(event, compact=True), file=sys.stderr, flush=True)
                else:
                    emit(json_text(event, compact=True) + "\n", sink)
        if fmt == "text" and content:
            emit("\n", sink)
        if error is not None:
            raise CliError(f"服务端流式任务失败：{error}")
        if expect_done and not done:
            raise CliError(f"流式任务未收到完成事件（{terminal_kind}），结果不完整")
        return {"content": "".join(content), **context}
    if media == "application/json" or media.endswith("+json"):
        # httpx.Client.stream leaves real HTTP bodies unread until requested.
        # Read ordinary JSON responses here; keep NDJSON/SSE and file downloads incremental.
        response.read()
        value = response.json()
        emit(json_text(value, compact=fmt == "json") + "\n", sink)
        if isinstance(value, dict) and value.get("ok") is False:
            raise CliError("服务端返回 ok=false，请检查结果")
        return value
    if response.status_code == 204:
        return None
    if sink is not None:
        for chunk in response.iter_bytes():
            sink.write(chunk)
        return None
    if media.startswith("text/"):
        emit(response.read().decode("utf-8"), sink)
        return None
    raise CliError("该接口返回文件或未知类型，请通过 --output 指定文件", 2)
