#!/usr/bin/env python3
"""free-token-manager 免费 token 管家

管你散落在各家 AI 平台的免费额度：还剩多少、哪天过期、先用哪个。
纯本地运行，零第三方依赖。默认不联网；只有 sync / ask 会按你的
配置去请求对应平台（密钥只存在本地 config.json，只发给该平台本身）。

用法:
  python3 ftm.py list                 看板：额度、到期倒数、快过期警告
  python3 ftm.py sync                 自动查余额（OpenRouter/DeepSeek/硅基流动）
  python3 ftm.py ask "问题"           用先过期的平台直接问模型（需填 api_key 和 model）
  python3 ftm.py web [端口]           本地网页看板（默认 8765，只绑 127.0.0.1）
  python3 ftm.py add 名称 额度 到期日  添加条目（到期日 YYYY-MM-DD，可写 - 表示未知）
  python3 ftm.py update 名称 额度      更新剩余额度
  python3 ftm.py pick                 推荐下一个用哪个平台（先用快过期的）
  python3 ftm.py remind [天数]        输出 N 天内过期提醒，默认 3 天（适合放进定时任务）
  python3 ftm.py init                 生成带常见平台模板的 config.json
"""
import html
import json
import math
import os
import sys
import urllib.error
import urllib.request
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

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
    "Moonshot 月之暗面",
    "智谱 GLM",
]

# 已知平台的接口信息。balance_url 为公开的查余额接口（没有的平台留空，
# sync 会如实跳过）；base_url 为 OpenAI 兼容接口地址，供 ask 调用。
# 按名称关键词匹配，条目里写了 provider 字段则优先用它。
PROVIDERS = {
    "openrouter": {
        "keywords": ["openrouter"],
        "balance_url": "https://openrouter.ai/api/v1/auth/key",
        "base_url": "https://openrouter.ai/api/v1",
        "unit": "USD",
    },
    "deepseek": {
        "keywords": ["deepseek"],
        "balance_url": "https://api.deepseek.com/user/balance",
        "base_url": "https://api.deepseek.com",
        "unit": "CNY",
    },
    "siliconflow": {
        "keywords": ["siliconflow", "硅基流动"],
        "balance_url": "https://api.siliconflow.cn/v1/user/info",
        "base_url": "https://api.siliconflow.cn/v1",
        "unit": "CNY",
    },
    "moonshot": {
        "keywords": ["moonshot", "月之暗面", "kimi"],
        "balance_url": "https://api.moonshot.cn/v1/users/me/balance",
        "base_url": "https://api.moonshot.cn/v1",
        "unit": "CNY",
    },
    "groq": {"keywords": ["groq"], "balance_url": "",
             "base_url": "https://api.groq.com/openai/v1", "unit": ""},
    "cerebras": {"keywords": ["cerebras"], "balance_url": "",
                 "base_url": "https://api.cerebras.ai/v1", "unit": ""},
    "gemini": {"keywords": ["gemini"], "balance_url": "",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "unit": ""},
    "modelscope": {"keywords": ["modelscope", "魔搭"], "balance_url": "",
                   "base_url": "https://api-inference.modelscope.cn/v1", "unit": ""},
    "bailian": {"keywords": ["bailian", "百炼", "dashscope"], "balance_url": "",
                "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                "unit": ""},
    "zhipu": {"keywords": ["智谱", "glm", "zhipu"], "balance_url": "",
              "base_url": "https://open.bigmodel.cn/api/paas/v4", "unit": ""},
}


def provider_of(entry):
    """条目属于哪个已知平台：先看 provider 字段，再按名称关键词匹配。"""
    p = (entry.get("provider") or "").strip().lower()
    if p in PROVIDERS:
        return p
    name = (entry.get("name") or "").lower()
    for key, info in PROVIDERS.items():
        if any(k in name for k in info["keywords"]):
            return key
    return None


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
    data = {"platforms": [{"name": n, "quota": None, "expires": None, "api_key": "",
                           "model": "", "note": ""} for n in TEMPLATES]}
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


def fetch_json(url, api_key, payload=None, timeout=20):
    """带 Bearer 密钥请求 JSON。payload 为 None 时 GET，否则 POST。"""
    headers = {"Authorization": f"Bearer {api_key}",
               "Content-Type": "application/json"}
    body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_balance(provider, data):
    """从各平台查余额接口的返回里取剩余额度，取不到返回 None（不编造）。"""
    try:
        if provider == "openrouter":
            d = data.get("data") or {}
            v = d.get("limit_remaining")
            return float(v) if v is not None else None
        if provider == "deepseek":
            infos = data.get("balance_infos") or []
            if infos:
                return float(infos[0]["total_balance"])
            return None
        if provider == "siliconflow":
            d = data.get("data") or {}
            v = d.get("totalBalance", d.get("balance"))
            return float(v) if v is not None else None
        if provider == "moonshot":
            d = data.get("data") or {}
            v = d.get("available_balance")
            return float(v) if v is not None else None
    except (TypeError, ValueError, KeyError):
        return None
    return None


def sync_entry(entry, fetcher=fetch_json):
    """查一个条目的余额。返回 (状态, 说明)；成功时原地更新 quota/unit/synced_at。"""
    provider = provider_of(entry)
    if not provider or not PROVIDERS[provider]["balance_url"]:
        return "skip", "该平台没有公开查余额接口，手动维护"
    if not entry.get("api_key"):
        return "skip", "没填 api_key，跳过"
    try:
        data = fetcher(PROVIDERS[provider]["balance_url"], entry["api_key"])
    except Exception as exc:  # 网络/鉴权错误如实报，不编造数字
        return "error", f"查询失败：{exc}"
    balance = parse_balance(provider, data)
    if balance is None:
        return "error", "接口返回里没找到余额字段，未更新"
    entry["quota"] = balance
    entry["unit"] = PROVIDERS[provider]["unit"]
    entry["synced_at"] = datetime.now().isoformat(timespec="seconds")
    return "ok", f"余额 {balance} {entry['unit']}".strip()


def cmd_sync(path=CONFIG, fetcher=fetch_json):
    data = load(path)
    if not data["platforms"]:
        print("还没有条目。先运行 python3 ftm.py init。")
        return 0
    ok = 0
    for e in data["platforms"]:
        state, msg = sync_entry(e, fetcher)
        mark = {"ok": "✓", "skip": "-", "error": "✗"}[state]
        print(f"{mark} {e.get('name','')}：{msg}")
        ok += state == "ok"
    if ok:
        save(data, path)
    print(f"同步完成：{ok} 个平台更新了余额。")
    return 0


def ask_entry(entry, question, fetcher=fetch_json):
    """用一个条目的 OpenAI 兼容接口问模型，返回回复文本。"""
    provider = provider_of(entry)
    base = entry.get("base_url") or (PROVIDERS[provider]["base_url"] if provider else "")
    if not base:
        raise ValueError(f"「{entry.get('name')}」不知道接口地址，在 config.json 里填 base_url")
    if not entry.get("api_key"):
        raise ValueError(f"「{entry.get('name')}」没填 api_key")
    if not entry.get("model"):
        raise ValueError(f"「{entry.get('name')}」没填 model（模型名）")
    data = fetcher(base.rstrip("/") + "/chat/completions", entry["api_key"],
                   {"model": entry["model"],
                    "messages": [{"role": "user", "content": question}]})
    return data["choices"][0]["message"]["content"]


def cmd_ask(question, path=CONFIG, today=None, fetcher=fetch_json):
    data = load(path)
    # 先用快过期的；但必须填了 api_key 和 model 才能调用
    usable = {"platforms": [e for e in data["platforms"]
                             if e.get("api_key") and e.get("model")]}
    e = pick(usable, today)
    if e is None:
        print("没有能调用的平台：请在 config.json 里给至少一个平台填 api_key 和 model，"
              "并确保它有额度、没过期。")
        return 1
    print(f"用 {e['name']}（{e['model']}，{status(e, today)}）回答：\n")
    try:
        print(ask_entry(e, question, fetcher))
    except Exception as exc:
        print(f"调用失败：{exc}")
        return 1
    return 0


def render_html(data, today=None):
    rows = sorted(data["platforms"],
                  key=lambda e: (days_left(e, today) is None,
                                 days_left(e, today) or 0))
    trs = []
    for e in rows:
        left = days_left(e, today)
        cls = "warn" if left is not None and 0 <= left <= 3 else (
            "dead" if left is not None and left < 0 else "")
        quota = fmt_amount(e.get("quota"))
        if e.get("unit"):
            quota += f" {html.escape(str(e['unit']))}"
        trs.append(
            f'<tr class="{cls}"><td>{html.escape(str(e.get("name","")))}</td>'
            f"<td>{quota}</td><td>{html.escape(str(e.get('expires') or '-'))}</td>"
            f"<td>{html.escape(status(e, today))}</td></tr>")
    return ("<!DOCTYPE html><html lang=zh><head><meta charset=utf-8>"
            "<title>免费 token 管家</title><style>"
            "body{font-family:system-ui;margin:2rem;background:#111;color:#eee}"
            "table{border-collapse:collapse;width:100%}"
            "td,th{padding:.5rem .8rem;border-bottom:1px solid #333;text-align:left}"
            ".warn td{color:#ffb020}.dead td{color:#666;text-decoration:line-through}"
            "</style></head><body><h1>免费 token 管家</h1>"
            "<table><tr><th>平台<th>剩余额度<th>到期<th>状态</tr>"
            + "".join(trs) + "</table></body></html>")


def cmd_web(port=8765, path=CONFIG):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = render_html(load(path)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", port), Handler)
    print(f"看板在 http://127.0.0.1:{port} （只绑本机，Ctrl+C 退出）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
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
        if cmd == "sync":
            return cmd_sync()
        if cmd == "ask" and args:
            return cmd_ask(" ".join(args))
        if cmd == "web" and len(args) <= 1:
            return cmd_web(port=int(args[0]) if args else 8765)
    except ValueError as exc:
        print(f"参数不对：{exc}")
        return 2
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
