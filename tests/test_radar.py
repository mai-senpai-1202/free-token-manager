import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import ftm

TODAY = date(2026, 12, 27)


def make_config(entries):
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    os.unlink(path)
    ftm.save({"platforms": entries}, path)
    return path


class TestRadar(unittest.TestCase):
    def test_old_entry_migrates_to_ai_token(self):
        path = make_config([{"name": "旧平台", "quota": 100,
                             "expires": "2026-12-20", "api_key": "k"}])
        e = ftm.load(path)["platforms"][0]
        self.assertEqual(e["category"], "ai_token")
        self.assertEqual(e["quota_remaining"], 100)
        self.assertEqual(e["api_key"], "k")

    def test_non_ai_entry_strips_key(self):
        path = make_config([{"name": "盘", "category": "storage", "quota": 10,
                             "expires": "2027-01-01", "api_key": "secret"}])
        e = ftm.load(path)["platforms"][0]
        self.assertEqual(e["api_key"], "")

    def test_templates_cover_categories(self):
        cats = {t[0] for t in ftm.RADAR_TEMPLATES}
        self.assertTrue({"ai_token", "cloud", "storage", "api_quota",
                         "subscription"} <= cats)
        self.assertGreaterEqual(len(ftm.RADAR_TEMPLATES), 16)
        for cat, *_ in ftm.RADAR_TEMPLATES:
            self.assertIn(cat, ftm.CATEGORIES)

    def test_template_entry_fields(self):
        e = ftm.radar_template_entry("OpenRouter", "2027-06-30", 9.5)
        self.assertEqual(e["category"], "ai_token")
        self.assertEqual(e["quota_remaining"], 9.5)
        self.assertIsNone(e["quota_total"])
        self.assertIn("console_url", e)
        self.assertIn("reset_cycle", e)

    def test_ics_reminders(self):
        ics = ftm.export_ics_text(
            [ftm.radar_template_entry("Gemini", "2027-06-30")])
        self.assertIn("BEGIN:VCALENDAR", ics)
        self.assertEqual(ics.count("BEGIN:VALARM"), 4)
        for d in (30, 7, 3, 1):
            self.assertIn(f"TRIGGER:-P{d}D", ics)

    def test_ics_escapes_special_chars_in_name(self):
        ics = ftm.export_ics_text(
            [{"name": "A,B;C\\D\nE", "expires": "2027-01-01"}])
        self.assertIn(r"SUMMARY:A\,B\;C\\D\nE 免费额度到期", ics)
        # 原始换行不能出现在名称里，否则会截断 ICS 行
        for line in ics.split("\r\n"):
            self.assertNotEqual(line, "E 免费额度到期")

    def test_ics_has_dtstamp(self):
        # RFC 5545 要求每个 VEVENT 带 DTSTAMP，缺了部分日历应用拒绝导入
        ics = ftm.export_ics_text(
            [{"name": "甲", "expires": "2027-01-01"},
             {"name": "乙", "expires": "2027-02-01"}],
            now=datetime(2026, 12, 30, 2, 51, 41, tzinfo=timezone.utc))
        self.assertEqual(ics.count("DTSTAMP:20261230T025141Z"), 2)

    def test_ics_folds_long_lines(self):
        # RFC 5545：物理行 <= 75 字节，长中文名要折行且展开后内容完整
        name = "示例平台" * 20
        ics = ftm.export_ics_text([{"name": name, "expires": "2027-01-01"}])
        for line in ics.split("\r\n"):
            self.assertLessEqual(len(line.encode("utf-8")), 75)
        unfolded = ics.replace("\r\n ", "")
        self.assertIn(f"SUMMARY:{name} 免费额度到期", unfolded)

    def test_grouping_and_dashboard_category(self):
        entries = [ftm.radar_template_entry("Groq", "2027-01-01"),
                   ftm.radar_template_entry("iCloud", "2027-02-01")]
        self.assertEqual(set(ftm.group_by_category(entries)),
                         {"ai_token", "storage"})
        html = ftm.render_html({"platforms": entries}, today=TODAY)
        self.assertIn("AI token", html)
        self.assertIn("存储", html)

    def test_pick_ignores_non_ai(self):
        data = {"platforms": [
            {"name": "server", "category": "cloud", "quota": 1,
             "expires": "2026-12-28"},
            {"name": "ai", "category": "ai_token", "quota": 100,
             "expires": "2027-06-01"}]}
        self.assertEqual(ftm.pick(data, TODAY)["name"], "ai")
        self.assertIsNone(ftm.pick(
            {"platforms": [data["platforms"][0]]}, TODAY))


if __name__ == "__main__":
    unittest.main()
