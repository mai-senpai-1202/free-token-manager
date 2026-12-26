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


if __name__ == "__main__":
    unittest.main()
