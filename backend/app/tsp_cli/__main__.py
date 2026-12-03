"""Unified CLI for the Tick Stock Panel workbench."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from contextlib import ExitStack
from importlib.metadata import entry_points
from pathlib import Path

import httpx

from app import __version__
from app.tsp_cli.client import (
    CliError,
    Workbench,
    consume,
    emit,
    json_text,
    output_sink,
    password,
    path_for,
)
from app.tsp_cli.commands import COMMANDS, Command


STREAM_TERMINALS = {
    "/api/backtest/strategy/stream": "done",
    "/api/backtest/optimize-robust/stream": "done",
    "/api/backtest/walkforward/stream": "done",
    "/api/backtest/mining/runs/{run_id}/events": "succeeded",
    "/api/strategies/build/stream": "result",
}

ENGINES = {
    "data": "tivelo-data", "backtest": "tivelo-backtest",
    "market": "tivelo-market-cn", "extensions": "tivelo-extensions",
}


def common(p):
    p.add_argument("--query", action="append", default=[], metavar="KEY=VALUE")
    p.add_argument("--param", action="append", default=[], metavar="KEY=VALUE", help="路径参数")
    p.add_argument("--body", help="JSON、@文件或 -（标准输入）")
    p.add_argument("--field", action="append", default=[], metavar="KEY=JSON_OR_STRING")
    p.add_argument("--form", action="append", default=[], metavar="KEY=VALUE")
    p.add_argument("--file", action="append", default=[], metavar="KEY=PATH")
    p.add_argument("--header", action="append", default=[], metavar="KEY=VALUE",
                   help="仅允许 Last-Event-ID")
    p.add_argument("--output", help="输出文件（流式文本/JSONL/原始文件）")
    p.add_argument("--overwrite", action="store_true", help="允许覆盖输出文件")
    p.add_argument("--yes", action="store_true", help="确认此 API 请求；不批准 AI 动作")


def parser():
    p = argparse.ArgumentParser(prog="tsp", description="A 股量化工作台统一命令行")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--base", default=os.getenv("TSP_BASE", "http://127.0.0.1:3018"))
    p.add_argument("--session", action="store_true", help="显式使用管理密码会话")
    p.add_argument("--format", choices=["text", "json"], default="text")
    p.add_argument("--timeout", type=float, default=300, help="HTTP 空闲超时秒数")
    sub = p.add_subparsers(dest="group", required=True)
    sub.add_parser("status", help="服务健康检查")
    init = sub.add_parser("init", help="首次设置访问密码")
    init.add_argument("--yes", action="store_true")
    start = sub.add_parser("start", help="前台运行后端服务")
    start.add_argument("--host", default="127.0.0.1")
    start.add_argument("--port", type=int, default=3018)
    start.add_argument("--env-file", type=Path)
    engine = sub.add_parser("engine", help="调用独立 Tivelo 引擎")
    engine.add_argument("name", choices=ENGINES)
    engine.add_argument("args", nargs=argparse.REMAINDER)
    api = sub.add_parser("api", help="动态发现和调用服务端接口")
    ap = api.add_subparsers(dest="action", required=True)
    listing = ap.add_parser("list", help="列出当前契约端点")
    listing.add_argument("--prefix", default="")
    describe = ap.add_parser("describe", help="查看接口及参数契约")
    describe.add_argument("method", choices=["GET", "POST", "PUT", "PATCH", "DELETE"], type=str.upper)
    describe.add_argument("path")
    call = ap.add_parser("call", help="调用真实契约中的接口")
    call.add_argument("method", choices=["GET", "POST", "PUT", "PATCH", "DELETE"], type=str.upper)
    call.add_argument("path")
    common(call)
    groups = {}
    for (group, action), command in COMMANDS.items():
        if group not in groups:
            groups[group] = sub.add_parser(group).add_subparsers(dest="action", required=True)
        leaf = groups[group].add_parser(action, help=command.description)
        for name, _ in command.positional:
            leaf.add_argument(name)
        common(leaf)
        if action in ("analyze", "recap"):
            leaf.add_argument("--focus")
        if group in ("stock", "index") and action == "daily":
            leaf.add_argument("--days", type=int)
        if group == "market" and action == "recap":
            leaf.add_argument("--date")
        if group == "data" and action == "sync":
            leaf.add_argument("--wait", action="store_true", help="等待任务真实完成")
            leaf.add_argument("--wait-timeout", type=float, default=1800)
    chat = groups["ai"].add_parser("chat", help="单轮或交互式工作台助手")
    chat.add_argument("prompt", nargs="?")
    chat.add_argument("--yes", action="store_true")
    agent = sub.add_parser("agent", help="单轮 AI 助手，JSONL 事件输出")
    agent.add_argument("prompt")
    agent.add_argument("--yes", action="store_true")
    return p


def pairs(items):
    result = []
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise CliError(f"参数需使用 KEY=VALUE：{item!r}", 2)
        result.append((key, value))
    return result


def mapping(items):
    result = dict(pairs(items))
    if len(result) != len(items):
        raise CliError("路径/字段/请求头参数不能重复", 2)
    return result


def json_value(raw):
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def read_body(raw):
    if raw is None:
        return None
    if raw == "-":
        raw = sys.stdin.read()
    elif raw.startswith("@"):
        raw = Path(raw[1:]).read_text(encoding="utf-8")
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise CliError("请求体不是合法 JSON", 2) from exc


def confirm(message, yes):
    if yes:
        return
    if not sys.stdin.isatty():
        raise CliError("此请求需要明确确认；非交互模式请使用 --yes", 2)
    print(message + " [y/N] ", file=sys.stderr, end="", flush=True)
    if sys.stdin.readline().strip().lower() != "y":
        raise CliError("用户取消请求", 2)


def needs_confirmation(method, path):
    # Several historical GET endpoints submit heavy computation tasks.
    return method != "GET" or path.endswith("/stream") and path.startswith("/api/backtest/")


def prepare(args, command):
    path_values = mapping(args.param)
    query = pairs(args.query)
    body = read_body(args.body)
    fields = {k: json_value(v) for k, v in mapping(args.field).items()}
    for name, dest in command.positional:
        value = getattr(args, name)
        if dest == "path":
            if name in path_values:
                raise CliError(f"重复路径参数 {name}", 2)
            path_values[name] = value
        elif dest == "query":
            if any(k == name for k, _ in query):
                raise CliError(f"重复查询参数 {name}", 2)
            query.append((name, value))
        else:
            if name in fields or isinstance(body, dict) and name in body:
                raise CliError(f"重复请求字段 {name}", 2)
            fields[name] = value
    for name, key in (("focus", "focus"), ("date", "as_of")):
        value = getattr(args, name, None)
        if value is not None:
            if key in fields or isinstance(body, dict) and key in body:
                raise CliError(f"重复请求字段 {key}", 2)
            fields[key] = value
    days = getattr(args, "days", None)
    if days is not None:
        if any(k == "days" for k, _ in query):
            raise CliError("重复 days 参数", 2)
        query.append(("days", str(days)))
    if fields:
        if body is not None and not isinstance(body, dict):
            raise CliError("--field 仅能与 JSON 对象合用", 2)
        if isinstance(body, dict) and body.keys() & fields.keys():
            raise CliError("JSON 请求体与 --field 存在重复字段", 2)
        body = {**(body or {}), **fields}
    if args.body is not None and body is None:
        raise CliError("JSON null 请求体不支持，请提供具体请求数据", 2)
    if (body is not None) and (args.form or args.file):
        raise CliError("JSON 与表单/文件请求不可混用", 2)
    headers = mapping(args.header)
    if any(k.lower() != "last-event-id" for k in headers):
        raise CliError("自定义请求头仅支持 Last-Event-ID", 2)
    return path_for(command.path, path_values), query, body, headers


def perform(wb, args, command):
    path, query, body, headers = prepare(args, command)
    op, spec = wb.operation(command.method, command.path)
    if command.path == "/api/custom/assistant/chat":
        require_confirmation_contract(op, spec)
        if not isinstance(body, dict):
            raise CliError("助手请求体必须是 JSON 对象", 2)
        body["require_action_confirmation"] = True
    if body is None and not args.form and not args.file:
        request_body = op.get("requestBody", {})
        if request_body.get("required") and "application/json" in request_body.get("content", {}):
            body = {}
    if getattr(args, "wait", False) and not 0 < args.wait_timeout < float("inf"):
        raise CliError("等待时限必须为正数", 2)
    if needs_confirmation(command.method, path):
        confirm(f"执行 {command.method} {path}？", args.yes)
    wb.authenticate()
    with ExitStack() as stack:
        sink = stack.enter_context(output_sink(args.output, args.overwrite))
        kwargs = {"params": query, "headers": headers}
        if body is not None:
            kwargs["json"] = body
        if args.form:
            kwargs["data"] = mapping(args.form)
        if args.file:
            files = []
            for key, filename in pairs(args.file):
                file = stack.enter_context(Path(filename).open("rb"))
                files.append((key, (Path(filename).name, file)))
            kwargs["files"] = files
        with wb.client.stream(command.method, path, **kwargs) as response:
            if getattr(args, "wait", False):
                wb.check(response)
                initial = json.loads(response.read())
                result = wait_pipeline(wb, initial["job_id"], args.wait_timeout)
                emit(json_text(result, compact=args.format == "json") + "\n", sink)
            else:
                terminal = STREAM_TERMINALS.get(command.path, "done" if command.done else None)
                consume(wb, response, fmt=args.format, sink=sink,
                        expect_done=terminal is not None, terminal_kind=terminal or "done")


def wait_pipeline(wb, job_id, timeout):
    if not 0 < timeout < float("inf"):
        raise CliError("等待时限必须为正数", 2)
    deadline = time.monotonic() + timeout
    path = path_for("/api/pipeline/jobs/{job_id}", {"job_id": job_id})
    while True:
        result = wb.json("GET", path)
        status = result.get("status")
        if status == "succeeded":
            return result
        if status == "failed":
            raise CliError(f"同步任务 {job_id} 失败：{result.get('error', '未知原因')}")
        if status not in ("pending", "running"):
            raise CliError(f"同步任务 {job_id} 返回未知状态 {status}")
        print(f"任务 {job_id}：{result.get('progress', 0)}% {result.get('stage', '')}", file=sys.stderr)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CliError(f"等待超时，任务仍在服务端运行：{job_id}")
        time.sleep(min(2, remaining))


def require_confirmation_contract(op, spec):
    schema = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema", {})
    ref = schema.get("$ref", "")
    if ref.startswith("#/components/schemas/"):
        schema = spec.get("components", {}).get("schemas", {}).get(ref.rsplit("/", 1)[-1], {})
    if "require_action_confirmation" not in schema.get("properties", {}):
        raise CliError("服务端缺少助手逐请求确认契约，请升级到统一 CLI 对应版本", 2)


def chat(wb, args):
    op, spec = wb.operation("POST", "/api/custom/assistant/chat")
    require_confirmation_contract(op, spec)
    wb.authenticate()
    history = []
    one_shot = args.prompt is not None
    if not one_shot and not sys.stdin.isatty():
        raise CliError("无交互终端时请提供 prompt", 2)
    if one_shot:
        confirm("开始 AI 助手请求（可能消耗模型额度）？", args.yes)
    while True:
        if one_shot:
            prompt = args.prompt
        else:
            print("tsp> ", file=sys.stderr, end="", flush=True)
            line = sys.stdin.readline()
            if not line or line.strip() in ("/exit", "/quit"):
                return
            prompt = line.strip()
            if prompt == "/clear":
                history.clear()
                continue
        if not prompt or len(prompt) > 20000:
            raise CliError("问题长度须在 1 至 20000 字符", 2)
        history.append({"role": "user", "content": prompt})
        with wb.client.stream("POST", "/api/custom/assistant/chat", json={"messages": history[-199:], "require_action_confirmation": True}) as response:
            result = consume(wb, response, fmt="json" if args.group == "agent" else args.format,
                             expect_done=True)
        if one_shot:
            return
        if result["content"]:
            history.append({"role": "assistant", **result})
        else:
            history.pop()


def run_engine(args):
    name = ENGINES[args.name]
    entries = list(entry_points(group="console_scripts", name=name))
    if len(entries) != 1:
        raise CliError(f"未安装唯一的 {name} 引擎入口，请先同步项目依赖")
    previous = sys.argv
    try:
        values = args.args[1:] if args.args[:1] == ["--"] else args.args
        sys.argv = [name, *values]
        return entries[0].load()() or 0
    finally:
        sys.argv = previous


def dispatch(args, transport=None):
    if args.group == "engine":
        return run_engine(args)
    if args.group == "start":
        import uvicorn
        uvicorn.run("app.main:app", host=args.host, port=args.port, env_file=args.env_file)
        return 0
    if not 0 < args.timeout < float("inf"):
        raise CliError("HTTP 超时必须为正数", 2)
    with Workbench(args.base, token=os.getenv("TSP_TOKEN", ""), session=args.session or args.group == "init",
                   timeout=args.timeout, transport=transport) as wb:
        if args.group == "status":
            emit(json_text(wb.json("GET", "/health"), compact=args.format == "json") + "\n")
        elif args.group == "init":
            status = wb.json("GET", "/api/auth/status")
            if status.get("configured"):
                raise CliError("访问密码已设置；请使用 --session 登录", 2)
            confirm("首次设置访问密码？", args.yes)
            emit(json_text(wb.json("POST", "/api/auth/setup", json={"password": password()}),
                           compact=args.format == "json") + "\n")
        elif args.group == "api":
            if args.action == "list":
                rows = [{"method": method.upper(), "path": path, "summary": op.get("summary", ""),
                         "operation_id": op.get("operationId")}
                        for path, ops in sorted(wb.schema()["paths"].items()) if path.startswith(args.prefix)
                        for method, op in sorted(ops.items())
                        if method in ("get", "post", "put", "patch", "delete")]
                emit(json_text(rows, compact=args.format == "json") + "\n")
            elif args.action == "describe":
                op, spec = wb.operation(args.method, args.path)
                emit(json_text({"operation": op, "components": spec.get("components", {})},
                               compact=args.format == "json") + "\n")
            else:
                perform(wb, args, Command(args.method, args.path, "通用调用",
                                          done=args.path in ("/api/custom/assistant/chat", "/api/stock-analysis/analyze",
                                                             "/api/market-recap/analyze", "/api/financials/analyze")))
        elif args.group == "agent" or args.group == "ai" and args.action == "chat":
            chat(wb, args)
        else:
            perform(wb, args, COMMANDS[(args.group, args.action)])
    return 0


def main(argv=None):
    try:
        return dispatch(parser().parse_args(argv))
    except CliError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return exc.code
    except httpx.HTTPError as exc:
        # Do not echo the URL/query (which can contain short-lived event tickets).
        print(f"连接或传输失败：{type(exc).__name__}；检查服务地址、状态及超时", file=sys.stderr)
        return 4
    except (OSError, ValueError, KeyError) as exc:
        print(f"输入或响应处理失败：{type(exc).__name__}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("已停止客户端；后台任务请使用对应取消命令", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
