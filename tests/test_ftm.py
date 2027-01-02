import os
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import ftm

TODAY = date(2026, 12, 25)


def make_config(entries):
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    os.unlink(path)
    ftm.save({"platforms": entries}, path)
    return path


class TestPick(unittest.TestCase):
    def test_picks_soonest_expiring(self):
        data = {"platforms": [
            {"name": "A", "quota": 1000000, "expires": "2027-06-01"},
            {"name": "B", "quota": 50000, "expires": "2026-12-27"},
            {"name": "C", "quota": 9999999, "expires": "2026-12-20"},  # 已过期
            {"name": "D", "quota": 0, "expires": "2026-12-26"},        # 没额度
            {"name": "E", "quota": None, "expires": "2026-12-26"},     # 未填
        ]}
        self.assertEqual(ftm.pick(data, TODAY)["name"], "B")

    def test_no_expiry_falls_back_to_largest_quota(self):
        data = {"platforms": [
            {"name": "A", "quota": 100, "expires": None},
            {"name": "B", "quota": 200, "expires": None},
        ]}
        self.assertEqual(ftm.pick(data, TODAY)["name"], "B")

    def test_none_available(self):
        self.assertIsNone(ftm.pick({"platforms": []}, TODAY))


class TestCommands(unittest.TestCase):
    def setUp(self):
        self.path = make_config([])

    def tearDown(self):
        if os.path.exists(self.path):
            os.unlink(self.path)

    def test_add_update_list(self):
        self.assertEqual(ftm.cmd_add("魔搭", "300000", "2027-01-10", self.path), 0)
        self.assertEqual(ftm.cmd_add("魔搭", "1", "-", self.path), 1)  # 重复
        self.assertEqual(ftm.cmd_update("魔搭", "250000", self.path), 0)
        self.assertEqual(ftm.cmd_update("不存在", "1", self.path), 1)
        data = ftm.load(self.path)
        self.assertEqual(data["platforms"][0]["quota"], 250000)
        self.assertEqual(ftm.cmd_list(self.path, TODAY), 0)

    def test_remind(self):
        ftm.cmd_add("快过期", "10000", "2026-12-27", self.path)
        ftm.cmd_add("还早", "10000", "2027-06-01", self.path)
        self.assertEqual(ftm.cmd_remind(self.path, TODAY), 0)

    def test_remind_same_day_tie_and_window(self):
        # 同一天过期的两条不能让排序崩掉
        ftm.cmd_add("甲", "10000", "2026-12-27", self.path)
        ftm.cmd_add("乙", "20000", "2026-12-27", self.path)
        ftm.cmd_add("丙", "30000", "2027-01-04", self.path)  # 10 天后
        self.assertEqual(ftm.cmd_remind(self.path, TODAY), 0)
        self.assertEqual(ftm.cmd_remind(self.path, TODAY, within=14), 0)
        with self.assertRaises(ValueError):
            ftm.cmd_remind(self.path, TODAY, within=-1)

    def test_quota_must_be_non_negative_finite(self):
        for bad in ("-5", "nan", "inf", "-inf"):
            with self.assertRaises(ValueError):
                ftm.cmd_add("坏额度", bad, "2027-01-01", self.path)
        ftm.cmd_add("正常", "100", "2027-01-01", self.path)
        with self.assertRaises(ValueError):
            ftm.cmd_update("正常", "-1", self.path)
        self.assertEqual(ftm.load(self.path)["platforms"][0]["quota"], 100)

    def test_status(self):
        self.assertIn("今天过期", ftm.status({"expires": "2026-12-25"}, TODAY))
        self.assertIn("已过期", ftm.status({"expires": "2026-12-20"}, TODAY))
        self.assertIn("⚠", ftm.status({"expires": "2026-12-27"}, TODAY))
        self.assertEqual(ftm.status({"expires": None}, TODAY), "到期日未知")

    def test_init_templates_no_fake_numbers(self):
        path = self.path + ".init"
        try:
            self.assertEqual(ftm.cmd_init(path), 0)
            data = ftm.load(path)
            self.assertGreaterEqual(len(data["platforms"]), 8)
            for e in data["platforms"]:
                self.assertIsNone(e["quota"])   # 模板不编造额度数字
                self.assertIsNone(e["expires"])
            self.assertEqual(ftm.cmd_init(path), 1)  # 不覆盖已有
        finally:
            if os.path.exists(path):
                os.unlink(path)


class TestSync(unittest.TestCase):
    def test_parse_balance_each_provider(self):
        self.assertEqual(ftm.parse_balance(
            "openrouter", {"data": {"limit_remaining": 12.5}}), 12.5)
        self.assertEqual(ftm.parse_balance(
            "deepseek", {"balance_infos": [{"total_balance": "88.00"}]}), 88.0)
        self.assertEqual(ftm.parse_balance(
            "siliconflow", {"data": {"totalBalance": "3.2"}}), 3.2)
        self.assertEqual(ftm.parse_balance(
            "moonshot", {"data": {"available_balance": 7}}), 7.0)
        self.assertIsNone(ftm.parse_balance("openrouter", {"data": {}}))
        self.assertIsNone(ftm.parse_balance("deepseek", {}))

    def test_sync_updates_quota_and_skips(self):
        entry = {"name": "OpenRouter", "quota": None, "api_key": "k"}
        state, _ = ftm.sync_entry(
            entry, fetcher=lambda url, key: {"data": {"limit_remaining": 9.5}})
        self.assertEqual(state, "ok")
        self.assertEqual(entry["quota"], 9.5)
        self.assertEqual(entry["unit"], "USD")
        # 没填密钥、没接口的平台如实跳过，不编造
        self.assertEqual(ftm.sync_entry({"name": "DeepSeek", "api_key": ""})[0], "skip")
        self.assertEqual(ftm.sync_entry({"name": "Groq", "api_key": "k"})[0], "skip")
        self.assertEqual(ftm.sync_entry({"name": "不知名平台", "api_key": "k"})[0], "skip")

    def test_sync_error_reported_not_faked(self):
        entry = {"name": "DeepSeek", "quota": 5, "api_key": "k"}
        def boom(url, key):
            raise OSError("network down")
        state, msg = ftm.sync_entry(entry, fetcher=boom)
        self.assertEqual(state, "error")
        self.assertEqual(entry["quota"], 5)  # 失败不改原额度


class TestAsk(unittest.TestCase):
    def test_ask_uses_soonest_expiring_usable(self):
        path = make_config([
            {"name": "OpenRouter", "quota": 10, "expires": "2027-06-01",
             "api_key": "k1", "model": "m1"},
            {"name": "DeepSeek", "quota": 10, "expires": "2026-12-27",
             "api_key": "k2", "model": "m2"},
            {"name": "Groq", "quota": 10, "expires": "2026-12-26",
             "api_key": "", "model": ""},  # 没密钥不能调用
        ])
        seen = {}
        def fake(url, key, payload=None):
            seen["url"], seen["model"] = url, payload["model"]
            return {"choices": [{"message": {"content": "你好"}}]}
        try:
            self.assertEqual(ftm.cmd_ask("hi", path, TODAY, fetcher=fake), 0)
            self.assertIn("deepseek", seen["url"])
            self.assertEqual(seen["model"], "m2")
        finally:
            os.unlink(path)

    def test_ask_none_usable(self):
        path = make_config([{"name": "Groq", "quota": 10, "expires": None,
                             "api_key": "", "model": ""}])
        try:
            self.assertEqual(ftm.cmd_ask("hi", path, TODAY), 1)
        finally:
            os.unlink(path)


class TestWeb(unittest.TestCase):
    def test_render_html_escapes_and_warns(self):
        data = {"platforms": [
            {"name": "<script>x</script>", "quota": 100, "expires": "2026-12-27"},
            {"name": "乙", "quota": None, "expires": None},
        ]}
        page = ftm.render_html(data, TODAY)
        self.assertNotIn("<script>x</script>", page)
        self.assertIn("warn", page)
        self.assertIn("未填", page)


if __name__ == "__main__":
    unittest.main()


class TestAskRetryStats(unittest.TestCase):
    def _path(self):
        return make_config([
            {"name": "DeepSeek", "quota": 10, "expires": "2026-12-27",
             "api_key": "k2", "model": "m2"},
            {"name": "OpenRouter", "quota": 10, "expires": "2027-06-01",
             "api_key": "k1", "model": "m1"},
        ])

    def test_ask_falls_back_to_next_and_records_usage(self):
        path = self._path()
        def fake(url, key, payload=None):
            if "deepseek" in url:
                raise OSError("down")
            return {"choices": [{"message": {"content": "好"}}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 2,
                              "total_tokens": 5}}
        try:
            self.assertEqual(ftm.cmd_ask("hi", path, TODAY, fetcher=fake), 0)
            log = ftm.load(path)["usage_log"]
            self.assertEqual(len(log), 1)
            self.assertEqual(log[0]["platform"], "OpenRouter")
            self.assertEqual(log[0]["total_tokens"], 5)
            self.assertEqual(ftm.cmd_stats(path), 0)
        finally:
            os.unlink(path)

    def test_ask_all_fail_and_unknown_usage(self):
        path = self._path()
        def boom(url, key, payload=None):
            raise OSError("down")
        try:
            self.assertEqual(ftm.cmd_ask("hi", path, TODAY, fetcher=boom), 1)
            self.assertNotIn("usage_log", ftm.load(path))
            # usage 缺失记未知，不编造
            def no_usage(url, key, payload=None):
                return {"choices": [{"message": {"content": "好"}}]}
            self.assertEqual(ftm.cmd_ask("hi", path, TODAY, fetcher=no_usage), 0)
            self.assertIsNone(ftm.load(path)["usage_log"][0]["total_tokens"])
        finally:
            os.unlink(path)


class TestWebEdit(unittest.TestCase):
    def test_apply_web_update_validates(self):
        data = {"platforms": [{"name": "甲", "quota": 1, "expires": None}]}
        ftm.apply_web_update(data, {"idx": ["0"], "quota": ["42.5"],
                                    "expires": ["2027-01-01"]})
        self.assertEqual(data["platforms"][0]["quota"], 42.5)
        self.assertEqual(data["platforms"][0]["expires"], "2027-01-01")
        ftm.apply_web_update(data, {"idx": ["0"], "quota": [""], "expires": [""]})
        self.assertIsNone(data["platforms"][0]["quota"])
        with self.assertRaises(ValueError):
            ftm.apply_web_update(data, {"idx": ["9"], "quota": ["1"], "expires": [""]})
        with self.assertRaises(ValueError):
            ftm.apply_web_update(data, {"idx": ["0"], "quota": ["-1"], "expires": [""]})
        with self.assertRaises(ValueError):
            ftm.apply_web_update(data, {"idx": ["0"], "quota": ["1"],
                                        "expires": ["2027/01/01"]})

    def test_render_html_has_form_and_escapes_values(self):
        data = {"platforms": [{"name": "甲", "quota": '"><b>', "expires": None}]}
        page = ftm.render_html(data, TODAY)
        self.assertIn('method="post"', page)
        self.assertNotIn('"><b>', page)


class TestSyncNewProviders(unittest.TestCase):
    def test_parse_balance_stepfun_novita(self):
        self.assertEqual(ftm.parse_balance("stepfun", {"balance": 12.3}), 12.3)
        self.assertEqual(ftm.parse_balance(
            "novita", {"availableBalance": "25000"}), 2.5)
        self.assertIsNone(ftm.parse_balance("stepfun", {}))
        self.assertIsNone(ftm.parse_balance("novita", {}))


class TestRemindWebhook(unittest.TestCase):
    def test_remind_lines_and_webhook(self):
        path = make_config([
            {"name": "OpenRouter", "quota": 9.5, "expires": "2026-12-27"},
            {"name": "还早", "quota": 100, "expires": "2027-06-01"},
        ])
        try:
            lines = ftm.remind_lines(ftm.load(path), TODAY, 3)
            self.assertEqual(len(lines), 1)
            self.assertIn("9.5 USD", lines[0])  # 带单位
            sent = {}
            def poster(url, text):
                sent["url"], sent["text"] = url, text
                return True
            # 没填 webhook_url：不发
            self.assertEqual(ftm.cmd_remind(path, TODAY, 3, webhook=True,
                                            poster=poster), 0)
            self.assertEqual(sent, {})
            # 填了才发
            data = ftm.load(path)
            data["webhook_url"] = "https://example.com/hook"
            ftm.save(data, path)
            self.assertEqual(ftm.cmd_remind(path, TODAY, 3, webhook=True,
                                            poster=poster), 0)
            self.assertEqual(sent["url"], "https://example.com/hook")
            self.assertIn("OpenRouter", sent["text"])
            # quiet + 无提醒：静默返回 0
            self.assertEqual(ftm.cmd_remind(path, TODAY, 0, quiet=True), 0)
            with self.assertRaises(ValueError):
                ftm.post_webhook("ftp://x", "hi")
        finally:
            os.unlink(path)


class TestChat(unittest.TestCase):
    def test_chat_keeps_context_and_fails_over(self):
        path = make_config([
            {"name": "DeepSeek", "quota": 10, "expires": "2026-12-27",
             "api_key": "k2", "model": "m2"},
            {"name": "OpenRouter", "quota": 10, "expires": "2027-06-01",
             "api_key": "k1", "model": "m1"},
        ])
        seen = []
        def fake(url, key, payload=None):
            seen.append((url, [m["content"] for m in payload["messages"]]))
            if "deepseek" in url and len(payload["messages"]) > 2:
                raise OSError("down")  # 第二轮第一家挂掉，换家
            return {"choices": [{"message": {"content": "答"}}],
                    "usage": {"total_tokens": 5}}
        inputs = iter(["第一问", "第二问", "/exit"])
        out = []
        try:
            rc = ftm.cmd_chat(path, TODAY, fetcher=fake,
                              input_fn=lambda prompt="": next(inputs),
                              print_fn=out.append)
            self.assertEqual(rc, 0)
            # 第二轮换到 OpenRouter 时带了全部上下文（问1+答+问2）
            last_url, last_msgs = seen[-1]
            self.assertIn("openrouter", last_url)
            self.assertEqual(last_msgs, ["第一问", "答", "第二问"])
            self.assertEqual(len(ftm.load(path)["usage_log"]), 2)
        finally:
            os.unlink(path)

    def test_chat_none_usable(self):
        path = make_config([{"name": "Groq", "quota": 10, "expires": None,
                             "api_key": "", "model": ""}])
        try:
            self.assertEqual(ftm.cmd_chat(path, TODAY,
                                          input_fn=lambda prompt="": "/exit",
                                          print_fn=lambda *a: None), 1)
        finally:
            os.unlink(path)


class TestListUnits(unittest.TestCase):
    def test_unit_of_and_grouped_list(self):
        self.assertEqual(ftm.unit_of({"name": "OpenRouter"}), "USD")
        self.assertEqual(ftm.unit_of({"name": "DeepSeek"}), "CNY")
        self.assertEqual(ftm.unit_of({"name": "甲", "unit": "token"}), "token")
        self.assertEqual(ftm.unit_of({"name": "不知名"}), "未标注单位")
        path = make_config([
            {"name": "OpenRouter", "quota": 9.5, "expires": "2026-12-27"},
            {"name": "DeepSeek", "quota": 88, "expires": "2027-01-01"},
            {"name": "甲", "quota": 1000, "expires": None},
        ])
        try:
            self.assertEqual(ftm.cmd_list(path, TODAY), 0)
        finally:
            os.unlink(path)


class TestInstall(unittest.TestCase):
    def test_install_script_exists(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        with open(os.path.join(root, "install.sh"), encoding="utf-8") as f:
            script = f.read()
        self.assertIn(".local/bin", script)
        self.assertIn("chmod +x", script)


class TestAuditFixes(unittest.TestCase):
    """v0.5.0 完整自查修掉的问题，逐项回归。"""

    def _write(self, text):
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        return path

    def test_corrupt_config_friendly_error_not_traceback(self):
        for bad in ('not json{', '["list"]', '{"platforms":"oops"}',
                    '{"platforms":[{"name":"甲","quota":"很多"}]}',
                    '{"platforms":[{"name":"甲","quota":true}]}',
                    '{"platforms":[{"name":"甲","quota":-1}]}',
                    '{"platforms":[{"name":"甲","expires":"昨天"}]}',
                    '{"platforms":[{"quota":1}]}'):
            with self.assertRaises(ftm.ConfigError, msg=bad):
                ftm.load(self._write(bad))

    def test_save_chmods_0600_because_keys_inside(self):
        path = self._write("{}")
        ftm.save({"platforms": []}, path)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_ask_candidate_with_unknown_quota(self):
        # 按速率限流的免费平台没余额数字，填了 key/model 就该能用
        data = {"platforms": [
            {"name": "Groq", "quota": None, "expires": None,
             "api_key": "k", "model": "m"},
            {"name": "用完的", "quota": 0, "expires": None,
             "api_key": "k", "model": "m"},
            {"name": "过期的", "quota": None, "expires": "2026-12-20",
             "api_key": "k", "model": "m"},
        ]}
        self.assertEqual([e["name"] for e in ftm.ask_candidates(data, TODAY)],
                         ["Groq"])

    def test_remove_and_update_expires(self):
        path = make_config([])
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        ftm.cmd_add("甲", "100", "2027-01-01", path)
        self.assertIn("model", ftm.load(path)["platforms"][0])
        self.assertEqual(ftm.cmd_update("甲", "50", path, expires="2027-02-01"), 0)
        e = ftm.load(path)["platforms"][0]
        self.assertEqual((e["quota"], e["expires"]), (50, "2027-02-01"))
        self.assertEqual(ftm.cmd_remove("甲", path), 0)
        self.assertEqual(ftm.cmd_remove("甲", path), 1)
        self.assertEqual(ftm.load(path)["platforms"], [])

    def test_fmt_amount_no_trailing_zero(self):
        self.assertEqual(ftm.fmt_amount(2400000), "240万")
        self.assertEqual(ftm.fmt_amount(10000), "1万")
        self.assertEqual(ftm.fmt_amount(123456), "12.3万")
        self.assertEqual(ftm.fmt_amount(True), "未填")

    def test_parse_balance_rejects_garbage(self):
        self.assertIsNone(ftm.parse_balance("openrouter",
                                            {"data": {"limit_remaining": -5}}))
        self.assertIsNone(ftm.parse_balance("openrouter",
                                            {"data": {"limit_remaining": True}}))
        self.assertIsNone(ftm.parse_balance("stepfun", {"balance": "nan"}))
        self.assertIsNone(ftm.parse_balance("deepseek", "not-a-dict"))
        # 多币种优先人民币
        self.assertEqual(ftm.parse_balance("deepseek", {"balance_infos": [
            {"currency": "USD", "total_balance": "1.00"},
            {"currency": "CNY", "total_balance": "88.00"}]}), 88.0)

    def test_sync_exit_code_reflects_errors(self):
        path = make_config([{"name": "DeepSeek", "quota": 5, "api_key": "k"}])
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        def boom(url, key):
            raise OSError("down")
        self.assertEqual(ftm.cmd_sync(path, fetcher=boom), 1)
        self.assertEqual(ftm.load(path)["platforms"][0]["quota"], 5)

    def test_fetch_json_refuses_plaintext_http_key(self):
        with self.assertRaises(ValueError):
            ftm.fetch_json("http://example.com/v1", "secret")
        with self.assertRaises(ValueError):
            ftm.fetch_json("ftp://example.com", "secret")

    def test_ask_bad_response_shape(self):
        entry = {"name": "Groq", "api_key": "k", "model": "m"}
        with self.assertRaises(ValueError):
            ftm.ask_entry(entry, "hi", fetcher=lambda *a, **k: {"choices": []})
        with self.assertRaises(ValueError):
            ftm.ask_entry(entry, "hi", fetcher=lambda *a, **k: {
                "choices": [{"message": {"content": None}}]})

    def test_usage_log_capped(self):
        data = {"usage_log": [{"platform": "旧"}] * 1500}
        ftm.record_usage(data, {"name": "甲", "model": "m"}, None)
        self.assertEqual(len(data["usage_log"]), 1000)

    def test_main_help_version_and_bad_args(self):
        self.assertEqual(ftm.main(["--help"]), 0)
        self.assertEqual(ftm.main(["--version"]), 0)
        self.assertEqual(ftm.main(["web", "99999"]), 2)
        self.assertEqual(ftm.main(["web", "abc"]), 2)
        self.assertEqual(ftm.main(["remind", "abc"]), 2)
        self.assertEqual(ftm.main(["list", "extra"]), 2)
        self.assertEqual(ftm.main(["boguscmd"]), 2)

    def test_render_html_carries_csrf_token(self):
        data = {"platforms": [{"name": "甲", "quota": 1, "expires": None}]}
        self.assertIn('name="token" value="tok123"',
                      ftm.render_html(data, TODAY, token="tok123"))

    def test_chat_clear(self):
        path = make_config([{"name": "Groq", "quota": None, "expires": None,
                             "api_key": "k", "model": "m"}])
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        seen = []
        def fake(url, key, payload=None):
            seen.append([m["content"] for m in payload["messages"]])
            return {"choices": [{"message": {"content": "答"}}]}
        inputs = iter(["第一问", "/clear", "第二问", "/exit"])
        rc = ftm.cmd_chat(path, TODAY, fetcher=fake,
                          input_fn=lambda prompt="": next(inputs),
                          print_fn=lambda *a: None)
        self.assertEqual(rc, 0)
        self.assertEqual(seen[-1], ["第二问"])  # 清空后不带旧上下文


class TestV060(unittest.TestCase):
    def test_sse_parse(self):
        self.assertEqual(ftm.parse_sse_line(
            'data: {"choices":[{"delta":{"content":"你"}}]}'), ("你", None))
        self.assertEqual(ftm.parse_sse_line("data: [DONE]"), ("", None))
        self.assertIsNone(ftm.parse_sse_line(": keepalive"))
        text, usage = ftm.parse_sse_line(
            'data: {"choices":[],"usage":{"total_tokens":9}}')
        self.assertEqual((text, usage["total_tokens"]), ("", 9))

    def test_stream_ask_and_failover_before_first_token(self):
        path = make_config([
            {"name": "DeepSeek", "quota": 10, "expires": "2026-12-27",
             "api_key": "k2", "model": "m2", "tier": 2},
            {"name": "OpenRouter", "quota": 10, "expires": "2027-06-01",
             "api_key": "k1", "model": "m1", "tier": 2}])
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        def streamer(url, key, payload=None):
            if "deepseek" in url:
                raise OSError("down")
            yield ("你", None)
            yield ("好", {"total_tokens": 5})
        out = []
        rc = ftm.cmd_ask("hi", path, TODAY, stream=True,
                         streamer=streamer, out=out.append)
        self.assertEqual(rc, 0)
        self.assertIn("你好", "".join(out))
        self.assertEqual(ftm.load(path)["usage_log"][0]["total_tokens"], 5)

    def test_stream_interrupted_no_retry(self):
        path = make_config([
            {"name": "DeepSeek", "quota": 10, "expires": "2026-12-27",
             "api_key": "k2", "model": "m2"},
            {"name": "OpenRouter", "quota": 10, "expires": "2027-06-01",
             "api_key": "k1", "model": "m1"}])
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        calls = []
        def streamer(url, key, payload=None):
            calls.append(url)
            yield ("半截", None)
            raise OSError("cut")
        out = []
        rc = ftm.cmd_ask("hi", path, TODAY, stream=True,
                         streamer=streamer, out=out.append)
        self.assertEqual(rc, 1)
        self.assertEqual(len(calls), 1)  # 已出字不换家重答
        self.assertIn("半截", "".join(out))

    def test_difficulty_and_tier_order(self):
        self.assertEqual(ftm.estimate_difficulty("你好"), "easy")
        self.assertEqual(ftm.estimate_difficulty("请证明这个数学定理"), "hard")
        data = {"platforms": [
            {"name": "强", "quota": 1, "expires": "2026-12-27",
             "api_key": "k", "model": "m", "tier": 3},
            {"name": "便宜", "quota": 1, "expires": "2027-06-01",
             "api_key": "k", "model": "m", "tier": 1}]}
        self.assertEqual(ftm.ask_candidates(data, TODAY, "easy")[0]["name"], "便宜")
        self.assertEqual(ftm.ask_candidates(data, TODAY, "hard")[0]["name"], "强")
        self.assertEqual(ftm.ask_candidates(data, TODAY)[0]["name"], "强")  # 默认先过期

    def test_stats_week_filters(self):
        path = make_config([])
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        data = ftm.load(path)
        data["usage_log"] = [
            {"time": "2026-12-01T10:00:00", "platform": "旧", "total_tokens": 100},
            {"time": "2026-12-25T10:00:00", "platform": "新", "total_tokens": 7}]
        ftm.save(data, path)
        self.assertEqual(ftm.cmd_stats(path, week=True, today=TODAY), 0)
        self.assertEqual(ftm.cmd_stats(path), 0)

    def test_trim_messages(self):
        msgs = [{"role": "system", "content": "s"}] + [
            {"role": "user" if i % 2 == 0 else "assistant", "content": str(i)}
            for i in range(30)]
        trimmed = ftm.trim_messages(msgs, max_messages=10, max_chars=10000)
        self.assertEqual(trimmed[0]["role"], "system")
        self.assertLessEqual(len(trimmed), 11)
        self.assertEqual(trimmed[-1]["content"], "29")
        big = [{"role": "user", "content": "x" * 5000},
               {"role": "assistant", "content": "y" * 5000},
               {"role": "user", "content": "问"}]
        self.assertEqual(ftm.trim_messages(big, max_chars=100),
                         [{"role": "user", "content": "问"}])

    def test_update_config_merges_fresh(self):
        path = make_config([{"name": "甲", "quota": 1, "expires": None}])
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        # 模拟 web 先改额度，命令行再合并用量，两边都不丢
        ftm.update_config(path, lambda d: d["platforms"][0].update(quota=42))
        ftm.update_config(path, lambda d: ftm.record_usage(
            d, {"name": "甲", "model": "m"}, {"total_tokens": 3}))
        data = ftm.load(path)
        self.assertEqual(data["platforms"][0]["quota"], 42)
        self.assertEqual(data["usage_log"][0]["total_tokens"], 3)

    def test_tier_validation_and_template_notes(self):
        path = make_config([{"name": "甲", "tier": 9}])
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        with self.assertRaises(ftm.ConfigError):
            ftm.load(path)
        self.assertIn("Cerebras", ftm.TEMPLATE_NOTES)

    def test_web_dash_expires_does_not_poison_config(self):
        # 网页看板到期日填 "-" 应存 null；旧版原样存 "-" 会让之后每次 load 报错
        data = {"platforms": [{"name": "甲", "quota": 1, "expires": "2027-01-01"}]}
        ftm.apply_web_update(data, {"idx": ["0"], "quota": ["5"], "expires": ["-"]})
        self.assertIsNone(data["platforms"][0]["expires"])
        path = make_config(data["platforms"])
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        self.assertIsNone(ftm.load(path)["platforms"][0]["expires"])
        # 已经被旧版写坏的配置读时救回；非补零日期统一成 YYYY-MM-DD
        path2 = make_config([{"name": "乙", "quota": 1, "expires": "-"}])
        self.addCleanup(lambda: os.path.exists(path2) and os.unlink(path2))
        self.assertIsNone(ftm.load(path2)["platforms"][0]["expires"])
        data2 = {"platforms": [{"name": "丙", "quota": 1, "expires": None}]}
        ftm.apply_web_update(data2, {"idx": ["0"], "quota": ["1"], "expires": ["2027-1-5"]})
        self.assertEqual(data2["platforms"][0]["expires"], "2027-01-05")



class TestTemplates(unittest.TestCase):
    def test_every_template_is_recognized_provider(self):
        # 模板加了新平台却没补 PROVIDERS 时 ask/route 会认不出，防再漏（如 Cohere）
        for name in ftm.TEMPLATES:
            self.assertIsNotNone(ftm.provider_of({"name": name}), name)
        self.assertEqual(ftm.PROVIDERS["cohere"]["base_url"],
                         "https://api.cohere.ai/compatibility/v1")

    def test_english_readme_lists_every_template(self):
        # 中英文 README 模板名单防脱节（英文版曾漏 Cohere）
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "..", "README.en.md"), encoding="utf-8") as f:
            en = f.read()
        for name in ftm.TEMPLATES:
            keywords = ftm.PROVIDERS[ftm.provider_of({"name": name})]["keywords"]
            self.assertTrue(any(k.lower() in en.lower() for k in keywords), name)
