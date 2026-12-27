#!/usr/bin/env python3
"""Offline regression tests for ftm router security fixes. No real keys/network."""
import importlib.util, json, pathlib, tempfile, threading, unittest, urllib.request, urllib.error
HERE = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("ftm", HERE / "ftm.py")
ftm = importlib.util.module_from_spec(spec); spec.loader.exec_module(ftm)

def cfg(tmp, token="test-token"):
    p = pathlib.Path(tmp) / "config.json"
    data = {"platforms": [{"name": "fake", "api_key": "fake-key", "model": "fake-model",
            "base_url": "https://example.invalid/v1", "quota": 100}],
            "router": {"token": token} if token else {}, "usage_log": []}
    p.write_text(json.dumps(data)); return str(p)

def req(port, path="/v1/models", headers=None, body=None):
    r = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode() if body else None,
        headers=headers or {}, method="POST" if body else "GET")
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()

def with_server(fn, token="test-token", streamer=None):
    with tempfile.TemporaryDirectory() as tmp:
        path = cfg(tmp, token)
        srv = ftm.make_route_server(0, path, streamer=streamer or ftm.fetch_stream)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
        try: fn(port, path)
        finally: srv.shutdown(); srv.server_close()

class RouterRegressionTest(unittest.TestCase):
    def test_token_autogen(self):
        # cmd_route would serve forever; verify generation logic via update_config path used there
        with tempfile.TemporaryDirectory() as tmp:
            path = cfg(tmp, token="")
            data = ftm.load(path)
            assert not str((data.get("router") or {}).get("token") or "")
            def gen(d): d.setdefault("router", {})["token"] = ftm.secrets.token_urlsafe(24)
            ftm.update_config(path, gen)
            data = ftm.load(path)
            assert len(data["router"]["token"]) >= 20
        print("PASS token_autogen")

    def test_no_token_rejected(self):
        with_server(lambda port, path: (
            (_ for _ in ()).throw(AssertionError(req(port))) if req(port)[0] != 401 else None))
        print("PASS no_token_401")

    def test_bad_origin_rejected(self):
        def fn(port, path):
            code, _ = req(port, headers={"Authorization": "Bearer test-token",
                                         "Origin": "https://evil.example"})
            assert code == 403, code
            code, _ = req(port, headers={"Authorization": "Bearer test-token",
                                         "Origin": "http://127.0.0.1:8766"})
            assert code == 200, code
        with_server(fn); print("PASS origin_check")

    def test_redirect_strips_auth(self):
        h = ftm._StripAuthRedirect()
        for old, new, keep in [
            ("https://a.example/v1", "http://a.example/v1", False),   # downgrade
            ("https://a.example/v1", "https://b.example/v1", False),  # cross-domain
            ("https://a.example/v1", "https://a.example/v2", True)]:  # same host https
            req0 = urllib.request.Request(old, headers={"Authorization": "Bearer fake"})
            new_req = h.redirect_request(req0, None, 302, "Found", {}, new)
            has = new_req.has_header("Authorization")
            assert has == keep, (old, new, has)
        print("PASS redirect_strip_auth")

    def test_cooldown_codes(self):
        for code in (402, 403, 429):
            ftm._ROUTE_COOLDOWN.clear()
            ftm._maybe_cooldown({}, {"name": "fake"}, code, "whatever")
            assert ftm._ROUTE_COOLDOWN.get("fake", 0) > 0, code
        ftm._ROUTE_COOLDOWN.clear()
        ftm._maybe_cooldown({}, {"name": "fake"}, 500, "boom")
        assert "fake" not in ftm._ROUTE_COOLDOWN
        print("PASS cooldown_402_403_429")

    def test_tool_calls_passthrough(self):
        line = 'data: {"choices":[{"delta":{"content":"","tool_calls":[{"index":0,"id":"call1","function":{"name":"f","arguments":"{}"}}]}}],"usage":{"total_tokens":3}}'
        text, usage = ftm.parse_sse_line(line)
        assert usage["_tool_calls"][0]["id"] == "call1", usage
        assert usage["total_tokens"] == 3
        def streamer(url, key, payload):
            yield ftm.parse_sse_line(line)
        def fn(port, path):
            code, body = req(port, "/v1/chat/completions",
                {"Authorization": "Bearer test-token", "Content-Type": "application/json"},
                {"model": "auto", "stream": True, "messages": [{"role": "user", "content": "hi"}]})
            assert code == 200, (code, body)
            assert "tool_calls" in body and "call1" in body, body
            assert "_tool_calls" not in body, body
        with_server(fn, streamer=streamer); print("PASS tool_calls_passthrough")


if __name__ == "__main__":
    unittest.main()
