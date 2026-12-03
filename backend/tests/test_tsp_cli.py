"""Transport and command regression tests, no market/account/model credentials."""
from __future__ import annotations

import json

import httpx
import pytest

from app.tsp_cli.__main__ import dispatch, parser, wait_pipeline
from app.tsp_cli.client import CliError, Workbench, path_for, safe_base, sse_events


def invoke(argv, handler):
    return dispatch(parser().parse_args(argv), httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def auth_env(monkeypatch):
    monkeypatch.setenv("TSP_TOKEN", "tsp-test")
    monkeypatch.setenv("TSP_PASSWORD", "test-password")


def spec(path, method="get", op=None):
    return httpx.Response(200, json={"paths": {path: {method: op or {}}}})


def test_health_without_server_login(capsys):
    def handler(req):
        assert req.url.path == "/health"
        return httpx.Response(200, json={"status": "ok"})

    assert invoke(["--format", "json", "status"], handler) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "ok"}


def test_token_query_and_stock_symbol(capsys):
    def handler(req):
        assert req.headers["authorization"] == "Bearer tsp-test"
        if req.url.path == "/api/openapi.json":
            assert req.url.params["tier"] == "a"
            return spec("/api/kline/daily")
        assert req.url.path == "/api/kline/daily"
        assert dict(req.url.params) == {"symbol": "002358.SZ", "days": "60"}
        return httpx.Response(200, json={"rows": [{"close": 7.3}]})

    assert invoke(["--format", "json", "stock", "daily", "002358.SZ", "--days", "60"], handler) == 0
    assert json.loads(capsys.readouterr().out)["rows"][0]["close"] == 7.3


def test_session_auth_body_logout(capsys):
    seen = []

    def handler(req):
        seen.append(req.url.path)
        assert "authorization" not in req.headers
        if req.url.path == "/openapi.json":
            return spec("/api/custom-signals", "post")
        if req.url.path == "/api/auth/status":
            return httpx.Response(200, json={"configured": True})
        if req.url.path == "/api/auth/login":
            assert json.loads(req.content) == {"password": "test-password"}
            return httpx.Response(200, json={"authenticated": True},
                                  headers={"set-cookie": "tf_session=unit; Path=/"})
        assert "tf_session=unit" in req.headers["cookie"]
        if req.url.path == "/api/custom-signals":
            assert json.loads(req.content) == {"name": "测试", "conditions": [{"value": 10}]}
        return httpx.Response(200, json={"ok": True})

    assert invoke(["--session", "signal", "create", "--field", "name=测试",
                   "--field", 'conditions=[{"value":10}]', "--yes"], handler) == 0
    assert seen == ["/openapi.json", "/api/auth/status", "/api/auth/login", "/api/custom-signals", "/api/auth/logout"]
    assert json.loads(capsys.readouterr().out)["ok"]


def test_token_cannot_call_management():
    def handler(req):
        assert req.url.path == "/api/openapi.json"
        return httpx.Response(200, json={"paths": {}})

    with pytest.raises(CliError, match="没有 POST"):
        invoke(["strategy", "save", "--body", "{}", "--yes"], handler)


def test_noninteractive_write_requires_confirmation(monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)

    def handler(req):
        assert req.url.path == "/api/openapi.json"
        return spec("/api/screener/run_preset", "post")

    with pytest.raises(CliError, match="明确确认"):
        invoke(["strategy", "scan", "demo"], handler)


def test_generic_path_repeated_queries(capsys):
    def handler(req):
        if req.url.path == "/api/openapi.json":
            return spec("/api/ext-data/{config_id}/rows")
        assert req.url.path == "/api/ext-data/example/rows"
        assert req.url.params.get_list("field") == ["a", "b"]
        return httpx.Response(200, json={"rows": []})

    invoke(["api", "call", "GET", "/api/ext-data/{config_id}/rows",
            "--param", "config_id=example", "--query", "field=a", "--query", "field=b"], handler)
    assert json.loads(capsys.readouterr().out) == {"rows": []}


@pytest.mark.parametrize("value", ["..", "../x", "%2f", "a/b", "a\\b"])
def test_path_rejects_invalid_segments(value):
    with pytest.raises(CliError):
        path_for("/api/ext-data/{id}/rows", {"id": value})


def test_insecure_credentials_and_url_rejected():
    for base in ("http://192.168.0.2:3018", "https://example.com/panel",
                 "https://user:secret@example.com", "http://localhost/?x=1"):
        with pytest.raises(CliError):
            safe_base(base, True)
    assert safe_base("http://127.0.0.1:3018", True) == "http://127.0.0.1:3018"


def test_server_403_not_retried():
    requests = []

    def handler(req):
        requests.append(req.url.path)
        if req.url.path == "/api/openapi.json":
            return spec("/api/paper/positions")
        return httpx.Response(403, json={"detail": "scope denied"})

    with pytest.raises(CliError, match="HTTP 403") as exc:
        invoke(["paper", "positions"], handler)
    assert exc.value.code == 3
    assert len(requests) == 2


def test_upload_and_binary_download(tmp_path):
    file = tmp_path / "source.csv"
    file.write_text("symbol\n002358.SZ\n")
    destination = tmp_path / "output.zip"

    def handler(req):
        if req.url.path == "/api/openapi.json":
            return spec("/api/watchlist/import-csv", "post")
        assert req.url.path == "/api/watchlist/import-csv"
        assert "multipart/form-data" in req.headers["content-type"]
        assert b"002358.SZ" in req.read()
        return httpx.Response(200, content=b"PK\x03\x04", headers={"content-type": "application/zip"})

    argv = ["api", "call", "POST", "/api/watchlist/import-csv",
            "--file", f"file={file}", "--form", "mode=append", "--output", str(destination), "--yes"]
    assert invoke(argv, handler) == 0
    assert destination.read_bytes() == b"PK\x03\x04"
    with pytest.raises(CliError, match="已存在"):
        invoke(argv, handler)
    assert destination.read_bytes() == b"PK\x03\x04"


def assistant_handler(req, *, content, calls, supported=True):
    calls.append(req.url.path)
    if req.url.path == "/openapi.json":
        op = {"requestBody": {"content": {"application/json": {"schema": {
            "properties": {"require_action_confirmation": {"type": "boolean"}} if supported else {},
        }}}}}
        return spec("/api/custom/assistant/chat", "post", op)
    if req.url.path == "/api/auth/status":
        return httpx.Response(200, json={"configured": True})
    if req.url.path == "/api/auth/login":
        return httpx.Response(200, json={"authenticated": True},
                              headers={"set-cookie": "tf_session=unit; Path=/"})
    if req.url.path == "/api/custom/assistant/chat":
        assert json.loads(req.content)["require_action_confirmation"] is True
        return httpx.Response(200, text=content, headers={"content-type": "application/x-ndjson"})
    if req.url.path.endswith("/decision"):
        assert json.loads(req.content) == {"approve": False}
    return httpx.Response(200, json={"ok": True})


def test_agent_stream_denies_action_noninteractively(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    calls = []
    events = [{"type": "action_confirm", "call_id": "abc", "name": "add_to_watchlist"},
              {"type": "delta", "content": "分析完成"}, {"type": "done"}]

    def handler(req):
        return assistant_handler(req, content="\n".join(map(json.dumps, events)), calls=calls)

    assert invoke(["--session", "agent", "分析行情", "--yes"], handler) == 0
    out = capsys.readouterr()
    assert [json.loads(line) for line in out.out.splitlines()] == events
    assert "/api/custom/assistant/actions/abc/decision" in calls
    assert "已拒绝" in out.err


def test_agent_rejects_old_contract():
    def handler(req):
        return assistant_handler(req, content="", calls=[], supported=False)

    with pytest.raises(CliError, match="逐请求确认契约"):
        invoke(["--session", "agent", "测试", "--yes"], handler)


@pytest.mark.parametrize("content, error", [
    ('{"type":"delta","content":"部分"}\n', "未收到完成事件"),
    ('{"type":"error","message":"no model"}\n', "no model"),
])
def test_agent_incomplete_or_failed_stream(content, error):
    def handler(req):
        return assistant_handler(req, content=content, calls=[])

    with pytest.raises(CliError, match=error):
        invoke(["--session", "agent", "测试", "--yes"], handler)


def test_sse_event_frames():
    assert list(sse_events([": ping", "id: 7", "event: update", 'data: {"n":1}', "", ""])) == [
        {"id": "7", "event": "update", "data": {"n": 1}},
    ]
    with pytest.raises(CliError, match="中断"):
        list(sse_events(["data: partial"]))


def test_pipeline_wait_success_and_failure(monkeypatch):
    monkeypatch.setattr("app.tsp_cli.__main__.time.sleep", lambda _: None)
    states = iter([{"status": "running", "progress": 40}, {"status": "succeeded", "result": {"n": 3}},
                   {"status": "failed", "error": "source unavailable"}])

    def handler(req):
        assert req.url.path == "/api/pipeline/jobs/job-1"
        return httpx.Response(200, json=next(states))

    with Workbench("http://127.0.0.1:3018", transport=httpx.MockTransport(handler)) as wb:
        assert wait_pipeline(wb, "job-1", 10)["result"] == {"n": 3}
        with pytest.raises(CliError, match="source unavailable"):
            wait_pipeline(wb, "job-1", 10)


@pytest.mark.parametrize("event, expected", [
    ("event: done\ndata: {\"returns\":0.12}\n\n", 0.12),
    ("event: progress\ndata: {\"pct\":50}\n\n", None),
])
def test_backtest_stream_requires_and_outputs_final_result(event, expected, capsys):
    def handler(req):
        if req.url.path == "/openapi.json":
            return spec("/api/backtest/strategy/stream")
        if req.url.path == "/api/auth/status":
            return httpx.Response(200, json={"configured": True})
        if req.url.path == "/api/auth/login":
            return httpx.Response(200, json={"authenticated": True},
                                  headers={"set-cookie": "tf_session=unit; Path=/"})
        if req.url.path == "/api/backtest/strategy/stream":
            assert req.url.params["strategy_id"] == "demo"
            assert not req.content
            return httpx.Response(200, text=event, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json={"ok": True})

    argv = ["--session", "backtest", "stream", "--query", "strategy_id=demo", "--yes"]
    if expected is None:
        with pytest.raises(CliError, match="未收到完成事件"):
            invoke(argv, handler)
        assert not capsys.readouterr().out
    else:
        assert invoke(argv, handler) == 0
        assert json.loads(capsys.readouterr().out)["returns"] == expected



def test_real_http_json_response_is_read_before_decoding(capsys):
    """MockTransport preloads response.json(); a real streamed socket does not."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/api/openapi.json?tier=a":
                value = {"paths": {"/api/overview/market": {"get": {}}}}
            elif self.path == "/api/overview/market":
                assert self.headers["Authorization"] == "Bearer tsp-test"
                value = {"rows": [{"close": 10.5}]}
            else:
                self.send_error(404)
                return
            payload = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            return

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            args = parser().parse_args([
                "--base", f"http://127.0.0.1:{server.server_port}",
                "--format", "json", "market", "overview",
            ])
            assert dispatch(args) == 0
            assert json.loads(capsys.readouterr().out) == {"rows": [{"close": 10.5}]}
        finally:
            server.shutdown()
            thread.join(timeout=5)
