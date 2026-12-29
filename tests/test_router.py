import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import ftm

TODAY = date(2026, 12, 27)


def entry(name, expires=None, price=None, tier=2, quota=1000):
    e = {"name": name, "quota": quota, "expires": expires,
         "api_key": "sk-test-" + name, "model": "model-" + name, "tier": tier,
         "base_url": "https://example.invalid/v1"}
    if price is not None:
        e["price_per_1k_tokens"] = price
    return e


def ok_body(model="m", tokens=2000):
    return {"choices": [{"message": {"role": "assistant", "content": "你好"}}],
            "model": model,
            "usage": {"prompt_tokens": 500, "completion_tokens": 1500,
                      "total_tokens": tokens}}


class TestRouteCandidates(unittest.TestCase):
    def setUp(self):
        ftm._ROUTE_COOLDOWN.clear()

    def test_expiring_first_then_cheap(self):
        data = {"platforms": [
            entry("便宜远期", "2027-06-01", price=0),
            entry("快过期付费", "2026-12-29", price=0.01),
            entry("快过期免费", "2026-12-29", price=0),
            entry("已过期", "2026-12-20"),
            entry("没额度", "2026-12-28", quota=0),
        ]}
        names = [e["name"] for e in ftm.route_candidates(data, TODAY)]
        self.assertEqual(names, ["快过期免费", "快过期付费", "便宜远期"])

    def test_hard_prefers_strong_tier(self):
        data = {"platforms": [
            entry("弱快过期", "2026-12-28", tier=1),
            entry("强远期", "2027-06-01", tier=3),
        ]}
        names = [e["name"] for e in
                 ftm.route_candidates(data, TODAY, difficulty="hard")]
        self.assertEqual(names[0], "强远期")

    def test_strategy_cheap_configurable(self):
        data = {"router": {"strategy": "cheap"}, "platforms": [
            entry("快过期付费", "2026-12-28", price=0.01),
            entry("免费远期", "2027-06-01", price=0),
        ]}
        names = [e["name"] for e in ftm.route_candidates(data, TODAY)]
        self.assertEqual(names[0], "免费远期")

    def test_cooldown_skips_rate_limited(self):
        data = {"platforms": [entry("甲", "2026-12-28"),
                              entry("乙", "2027-06-01")]}
        ftm._maybe_cooldown(data, data["platforms"][0], 429, "rate limit")
        names = [e["name"] for e in ftm.route_candidates(data, TODAY)]
        self.assertEqual(names, ["乙"])


class TestEstimate(unittest.TestCase):
    def test_free_is_full_saving(self):
        data = {"platforms": []}
        saved, cost = ftm.estimate_saving(data, entry("甲"), 2000)
        self.assertEqual(cost, 0)
        self.assertAlmostEqual(saved, 2 * ftm.DEFAULT_REFERENCE_PRICE_PER_1K)

    def test_reference_price_configurable(self):
        data = {"router": {"reference_price_per_1k_tokens": 0.01}}
        saved, cost = ftm.estimate_saving(
            data, entry("甲", price=0.004), 1000)
        self.assertAlmostEqual(saved, 0.006)
        self.assertAlmostEqual(cost, 0.004)

    def test_unknown_tokens_not_invented(self):
        self.assertEqual(ftm.estimate_saving({}, entry("甲"), None),
                         (None, None))


class TestRouteChat(unittest.TestCase):
    def setUp(self):
        ftm._ROUTE_COOLDOWN.clear()

    def test_failover_and_accounting(self):
        data = {"platforms": [entry("甲", "2026-12-28"),
                              entry("乙", "2027-06-01")]}
        calls = []

        def fetcher(e, payload):
            calls.append((e["name"], payload["model"]))
            if e["name"] == "甲":
                return 429, {"error": {"message": "rate limit"}}
            return 200, ok_body(e["model"])

        status, body, used, attempts = ftm.route_chat(
            data, {"model": "auto",
                   "messages": [{"role": "user", "content": "你好"}]},
            today=TODAY, fetcher=fetcher)
        self.assertEqual(status, 200)
        self.assertEqual(used["name"], "乙")
        self.assertEqual(attempts, ["甲", "乙"])
        self.assertEqual(calls[1][1], "model-乙")  # model 被换成该家的
        rec = data["usage_log"][-1]
        self.assertEqual(rec["via"], "route")
        self.assertEqual(rec["attempts"], ["甲", "乙"])
        self.assertEqual(rec["total_tokens"], 2000)
        self.assertGreater(rec["saved_estimate"], 0)

    def test_all_fail_returns_502(self):
        data = {"platforms": [entry("甲")]}
        status, body, used, _ = ftm.route_chat(
            data, {"messages": [{"role": "user", "content": "hi"}]},
            today=TODAY,
            fetcher=lambda e, p: (500, {"error": {"message": "boom"}}))
        self.assertEqual(status, 502)
        self.assertIsNone(used)
        self.assertIn("甲", body["error"]["message"])

    def test_no_provider_503(self):
        status, body, used, _ = ftm.route_chat(
            {"platforms": []},
            {"messages": [{"role": "user", "content": "hi"}]}, today=TODAY)
        self.assertEqual(status, 503)

    def test_named_model_first(self):
        data = {"platforms": [entry("甲", "2026-12-28"),
                              entry("乙", "2027-06-01")]}
        status, body, used, attempts = ftm.route_chat(
            data, {"model": "model-乙",
                   "messages": [{"role": "user", "content": "hi"}]},
            today=TODAY, fetcher=lambda e, p: (200, ok_body(e["model"])))
        self.assertEqual(used["name"], "乙")


class TestRouteServer(unittest.TestCase):
    def setUp(self):
        ftm._ROUTE_COOLDOWN.clear()
        fd, self.path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        os.unlink(self.path)
        # 服务器按真实今天选家，到期日必须相对今天算，写死日期会过期成时间炸弹
        soon = (date.today() + timedelta(days=1)).isoformat()
        far = (date.today() + timedelta(days=180)).isoformat()
        ftm.save({"router": {"token": "local-secret"},
                  "platforms": [entry("甲", soon),
                                entry("乙", far)]}, self.path)

        def fetcher(e, payload):
            if e["name"] == "甲":
                return 500, {"error": {"message": "down"}}
            return 200, ok_body(e["model"])

        def streamer(url, key, payload):
            yield ("你", None)
            yield ("好", {"prompt_tokens": 1, "completion_tokens": 2,
                          "total_tokens": 3})

        self.server = ftm.make_route_server(0, self.path, fetcher=fetcher,
                                            streamer=streamer)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        if os.path.exists(self.path):
            os.unlink(self.path)

    def _req(self, path, payload=None, token="local-secret"):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read().decode()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode()

    def test_chat_failover_and_log_saved(self):
        status, text = self._req("/v1/chat/completions", {
            "model": "auto",
            "messages": [{"role": "user", "content": "你好"}]})
        self.assertEqual(status, 200)
        self.assertIn("你好", text)
        log = ftm.load(self.path)["usage_log"]
        self.assertEqual(log[-1]["platform"], "乙")
        self.assertEqual(log[-1]["attempts"], ["甲", "乙"])

    def test_models_and_token_required(self):
        status, text = self._req("/v1/models")
        self.assertEqual(status, 200)
        self.assertIn('"auto"', text)
        status, _ = self._req("/v1/models", token="wrong")
        self.assertEqual(status, 401)

    def test_stream_passthrough(self):
        status, text = self._req("/v1/chat/completions", {
            "model": "auto", "stream": True,
            "messages": [{"role": "user", "content": "你好"}]})
        self.assertEqual(status, 200)
        self.assertIn("data:", text)
        self.assertIn("[DONE]", text)


class TestSavedStatsAndDashboard(unittest.TestCase):
    def test_saved_summary_and_html(self):
        data = {"platforms": [entry("甲", "2026-12-29")]}
        ftm.record_usage(data, data["platforms"][0],
                         {"prompt_tokens": 1, "completion_tokens": 1,
                          "total_tokens": 2000},
                         via="route", attempts=["甲"], reason="快过期先用",
                         difficulty="easy")
        s = ftm.saved_summary(data)
        self.assertEqual(s["calls"], 1)
        self.assertGreater(s["saved"], 0)
        self.assertEqual(s["free_ratio"], 1.0)
        page = ftm.render_html(data, today=TODAY, token="t")
        self.assertIn("本月已省", page)
        self.assertIn("选家日志", page)
        self.assertIn("prefers-color-scheme", page)
        self.assertNotIn("sk-test", page)  # 看板不露密钥

    def test_empty_dashboard_says_no_data(self):
        page = ftm.render_html({"platforms": []}, today=TODAY, token="t")
        self.assertIn("暂无", page)
        self.assertIn("还没有平台条目", page)


if __name__ == "__main__":
    unittest.main()
