#!/usr/bin/env python3
"""free-token-manager 免费 token 管家

管你散落在各家 AI 平台的免费额度：还剩多少、哪天过期、先用哪个。
纯本地运行，零第三方依赖，不联网，不上传任何数据。
密钥字段可选填，只存在你本地的 config.json 里，本工具绝不外发。

用法:
  python3 ftm.py list                 看板：额度、到期倒数、快过期警告
  python3 ftm.py add 名称 额度 到期日  添加条目（到期日 YYYY-MM-DD，可写 - 表示未知）
  python3 ftm.py update 名称 额度      更新剩余额度
  python3 ftm.py pick                 推荐下一个用哪个平台（先用快过期的）
  python3 ftm.py remind [天数]        输出 N 天内过期提醒，默认 3 天（适合放进定时任务）
  python3 ftm.py init                 生成带常见平台模板的 config.json
"""
import json
import math
import os
import sys
from datetime import date, datetime

CONFIG = os.environ.get("FTM_CONFIG", os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"))

# 常见有免费额度的平台模板。额度与到期日留空，由用户按自己账号填写。
# 本项目不编造各平台赠送数字，以各平台官网为准。
TEMPLATES = [
    "ModelScope 魔搭",
    "Alibaba Bailian 百炼",
    "SiliconFlow 硅基流动",
    "OpenRouter",
    "Groq",
    "Google Gemini",
    "DeepSeek",
    "Cerebras",
    "Cloudflare Workers AI",
]


def load(path=CONFIG):
    if not os.path.exists(path):
        return {"platforms": []}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    data.setdefault("platforms", [])
    return data


def save(data, path=CONFIG):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def parse_quota(s):
    """额度必须是非负有限数字；'-' 表示未填。"""
    if s == "-":
        return None
    q = float(s)
    if not math.isfinite(q) or q < 0:
        raise ValueError(f"额度必须是非负数字，收到 {s!r}")
    return int(q) if q == int(q) else q


def parse_date(s):
    if not s or s == "-":
        return None
    return datetime.strptime(s, "%Y-%m-%d").date()


def days_left(entry, today=None):
    d = parse_date(entry.get("expires"))
    if d is None:
        return None
    return (d - (today or date.today())).days


def fmt_amount(v):
    if v is None or v == "":
        return "未填"
    if isinstance(v, (int, float)) and v >= 10000:
        return f"{v / 10000:.1f}万"
    return str(v)


def status(entry, today=None):
    left = days_left(entry, today)
    if left is None:
        return "到期日未知"
    if left < 0:
        return f"已过期 {-left} 天"
    if left == 0:
        return "今天过期！"
    if left <= 3:
        return f"⚠ {left} 天后过期"
    return f"{left} 天后过期"


def cmd_init(path=CONFIG):
    if os.path.exists(path):
        print(f"{path} 已存在，不覆盖。")
        return 1
    data = {"platforms": [{"name": n, "quota": None, "expires": None, "api_key": "", "note": ""} for n in TEMPLATES]}
    save(data, path)
    print(f"已生成 {path}，把各平台剩余额度和到期日填进去，然后运行: python3 ftm.py list")
    return 0


def cmd_list(path=CONFIG, today=None):
    data = load(path)
    rows = data["platforms"]
    if not rows:
        print("还没有条目。先运行 python3 ftm.py init 生成模板，或用 add 添加。")
        return 0
    # 快过期的排前面，未知到期日的排后面
    def key(e):
        left = days_left(e, today)
        return (left is None, left if left is not None else 0)
    rows = sorted(rows, key=key)
    print(f"{'平台':<24}{'剩余额度':<14}{'到期':<14}状态")
    print("-" * 72)
    for e in rows:
        print(f"{e.get('name',''):<24}{fmt_amount(e.get('quota')):<14}{(e.get('expires') or '-'):<14}{status(e, today)}")
    return 0


def cmd_add(name, quota, expires, path=CONFIG):
    data = load(path)
    for e in data["platforms"]:
        if e.get("name") == name:
            print(f"「{name}」已存在，用 update 改额度。")
            return 1
    q = parse_quota(quota)
    parse_date(expires)  # 校验格式
    data["platforms"].append({"name": name, "quota": q, "expires": None if expires == "-" else expires, "api_key": "", "note": ""})
    save(data, path)
    print(f"已添加 {name}：额度 {fmt_amount(q)}，到期 {expires}")
    return 0


def cmd_update(name, quota, path=CONFIG):
    data = load(path)
    for e in data["platforms"]:
        if e.get("name") == name:
            e["quota"] = parse_quota(quota)
            save(data, path)
            print(f"已更新 {name}：剩余额度 {fmt_amount(e['quota'])}")
            return 0
    print(f"没找到「{name}」，先用 add 添加。")
    return 1


def pick(data, today=None):
    """先用快过期的：有额度、未过期、到期日最近的优先；都无到期日则额度多的优先。"""
    cands = []
    for e in data["platforms"]:
        q = e.get("quota")
        if not q:  # None 或 0 都跳过
            continue
        left = days_left(e, today)
        if left is not None and left < 0:
            continue
        cands.append(e)
    if not cands:
        return None
    def key(e):
        left = days_left(e, today)
        return (left is None, left if left is not None else 0, -(e.get("quota") or 0))
    return sorted(cands, key=key)[0]


def cmd_pick(path=CONFIG, today=None):
    e = pick(load(path), today)
    if e is None:
        print("没有可用额度了：条目为空、额度都用完或都过期了。")
        return 1
    print(f"下一个用：{e['name']}（剩 {fmt_amount(e.get('quota'))}，{status(e, today)}）")
    return 0


def cmd_remind(path=CONFIG, today=None, within=3):
    if within < 0:
        raise ValueError(f"天数不能为负，收到 {within}")
    data = load(path)
    hits = []
    for e in data["platforms"]:
        left = days_left(e, today)
        if left is not None and 0 <= left <= within and e.get("quota"):
            hits.append((left, e))
    if not hits:
        print(f"{within} 天内没有要过期的额度。")
        return 0
    for left, e in sorted(hits, key=lambda h: h[0]):
        when = "今天" if left == 0 else f"{left} 天后"
        print(f"⚠ {e['name']} 剩 {fmt_amount(e.get('quota'))}，{when}过期（{e.get('expires')}），赶紧用掉。")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(__doc__)
        return 0
    cmd, args = argv[0], argv[1:]
    try:
        if cmd == "init":
            return cmd_init()
        if cmd == "list":
            return cmd_list()
        if cmd == "add" and len(args) == 3:
            return cmd_add(*args)
        if cmd == "update" and len(args) == 2:
            return cmd_update(*args)
        if cmd == "pick":
            return cmd_pick()
        if cmd == "remind" and len(args) <= 1:
            return cmd_remind(within=int(args[0]) if args else 3)
    except ValueError as exc:
        print(f"参数不对：{exc}")
        return 2
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
