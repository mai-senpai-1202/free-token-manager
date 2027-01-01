#!/usr/bin/env python3
"""free-token-manager 免费 token 管家

管你散落在各家 AI 平台的免费额度：还剩多少、哪天过期、先用哪个。
纯本地运行，零第三方依赖。默认不联网；只有 sync / ask 会按你的
配置去请求对应平台（密钥只存在本地 config.json，只发给该平台本身）。

用法:
  python3 ftm.py list                 看板：额度、到期倒数、快过期警告
  python3 ftm.py sync                 自动查余额（有公开接口的平台）
  python3 ftm.py ask "问题"           流式回答；按难度选平台（简单优先便宜/快过期，难题优先强模型 tier），
                                      失败自动换下一家；--hard/--easy 手动指定难度，--no-stream 关流式
  python3 ftm.py chat                 连续对话（流式、多轮上下文自动截断，失败换家不丢上下文，/exit 退出）
  python3 ftm.py route [端口] [--hard]  AI 成本路由器：本地 OpenAI 兼容代理（默认 127.0.0.1:8766/v1），
                                      工具只对它说话，它按快过期>便宜选家、失败自动换家（--hard 强模型优先）
  python3 ftm.py stats [--week] [--saved]  用量统计（--week 最近 7 天；--saved 省钱估算与选家日志）
  python3 ftm.py web [端口]           本地网页看板，可改额度/到期日（默认 8765，只绑 127.0.0.1）
  python3 ftm.py add 名称 额度 到期日 [--category 品类]  添加条目（到期日 YYYY-MM-DD，可写 - 表示未知）
  python3 ftm.py radar [--category 品类]  全品类免费额度雷达：按紧急度排序
  python3 ftm.py templates            预置免费档模板列表
  python3 ftm.py add-template 模板名 到期日 [剩余额度]  按模板一键添加
  python3 ftm.py export-ics [文件]    导出到期日历（到期前 30/7/3/1 天提醒，默认 ftm-radar.ics）
  python3 ftm.py update 名称 额度 [到期日]  更新剩余额度（可顺带改到期日，- 表示未知）
  python3 ftm.py remove 名称          删除条目
  python3 ftm.py pick                 推荐下一个用哪个平台（先用快过期的）
  python3 ftm.py remind [天数] [--quiet] [--webhook]
                                      N 天内过期提醒，默认 3 天；--quiet 没提醒时不输出（适合定时任务）；
                                      --webhook 把提醒发到 config.json 里自填的 webhook_url（默认空=不发）
  python3 ftm.py init                 生成带常见平台模板的 config.json
"""
import contextlib
import html
import json
import math
import os
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "0.8.6"

# 省钱估算的付费参照价（USD / 每 1000 token）：只是估算口径，可在
# config.json 顶层 router.reference_price_per_1k_tokens 改成你自己的参照。
DEFAULT_REFERENCE_PRICE_PER_1K = 0.002


try:
    import fcntl
except ImportError:  # Windows 没有 fcntl，退化为进程内锁
    fcntl = None

import threading
_LOCKS = {}
_LOCKS_GUARD = threading.Lock()
_LOCK_DEPTHS = threading.local()


def _thread_lock(path):
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(os.path.abspath(path), threading.RLock())


@contextlib.contextmanager
def config_lock(path):
    """config.json 跨进程文件锁：web 看板与命令行同时改不会互相覆盖。
    同进程可重入（RLock + 线程本地深度计数，避免 flock 自锁死）。"""
    key = os.path.abspath(path)
    lock = _thread_lock(path)
    lock.acquire()
    depths = getattr(_LOCK_DEPTHS, "depths", None)
    if depths is None:
        depths = _LOCK_DEPTHS.depths = {}
    fd = None
    try:
        if fcntl is not None and depths.get(key, 0) == 0:
            parent = os.path.dirname(key)
            os.makedirs(parent, exist_ok=True)
            fd = os.open(path + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
        depths[key] = depths.get(key, 0) + 1
        yield
    finally:
        depths[key] -= 1
        if fd is not None:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        lock.release()


class ConfigError(Exception):
    """config.json 损坏或结构不对：报人话，不甩 traceback，也不覆盖原文件。"""

def default_config_path():
    """配置文件位置：FTM_CONFIG 环境变量优先；脚本旁已有 config.json 就用它
    （克隆仓库直接跑的老用法）；否则用 ~/.config/free-token-manager/config.json
    （install.sh 装成 ftm 命令后，配置不跟程序文件混在一起）。"""
    env = os.environ.get("FTM_CONFIG")
    if env:
        return env
    beside = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    if os.path.exists(beside):
        return beside
    return os.path.join(os.path.expanduser("~"), ".config",
                        "free-token-manager", "config.json")


CONFIG = default_config_path()

# 常见有免费额度的平台模板。额度与到期日留空，由用户按自己账号填写。
# 本项目不编造各平台赠送数字，以各平台官网为准。
# 2026-12-26 核查备注：Cerebras 现为需绑支付方式的一次性试用、非长期免费层；
# DeepSeek 官方未公布新人赠额（以账号实际赠送余额为准）；其余平台免费政策
# （免费层/新人额度/零费率模型）仍在，但规则常变，领取前看官网与控制台。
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
    "StepFun 阶跃星辰",
    "Novita AI",
    "Cohere",
]

TEMPLATE_NOTES = {
    "Cerebras": "2026-12-26 核查：一次性试用（需绑支付方式），非长期免费层，以官网为准",
    "DeepSeek": "2026-12-26 核查：官方未公布新人赠额，以账号实际赠送余额为准",
    "Cohere": "2026-12-31 核查：官方 Trial key 免费但限量，仅供测试、不可用于生产/商业，以官网为准",
}

# 已知平台的接口信息。balance_url 为公开的查余额接口（没有的平台留空，
# sync 会如实跳过）；base_url 为 OpenAI 兼容接口地址，供 ask 调用。
# 按名称关键词匹配，条目里写了 provider 字段则优先用它。
CATEGORIES = ("ai_token","cloud","storage","domain_cert","subscription","api_quota","other")
RADAR_FIELDS = ("category","provider_name","quota_total","quota_remaining","unit","expires","reset_cycle","action_hint","console_url","note")

CATEGORY_LABELS = {"ai_token":"AI token","cloud":"云服务器/算力","storage":"存储",
                   "domain_cert":"域名/证书","subscription":"订阅会员",
                   "api_quota":"API 额度","other":"其他"}
# 预置免费档模板：只写品类/单位/重置/控制台，不预填额度数字（以官网为准）
RADAR_TEMPLATES = [
    ("ai_token","魔搭 ModelScope","token","以官网为准","https://modelscope.cn"),
    ("ai_token","百炼","token","以官网为准","https://bailian.console.aliyun.com"),
    ("ai_token","OpenRouter","USD","以官网为准","https://openrouter.ai"),
    ("ai_token","Groq","token","以官网为准","https://console.groq.com"),
    ("ai_token","Gemini","token","以官网为准","https://aistudio.google.com"),
    ("cloud","AWS","USD","以官网为准","https://console.aws.amazon.com"),
    ("cloud","Azure","USD","以官网为准","https://portal.azure.com"),
    ("cloud","Oracle Cloud","USD","以官网为准","https://cloud.oracle.com"),
    ("cloud","Cloudflare","请求数","以官网为准","https://dash.cloudflare.com"),
    ("cloud","GitHub Codespaces","小时","每月","https://github.com/codespaces"),
    ("cloud","GitHub Actions","分钟","每月","https://github.com/settings/billing"),
    ("storage","Google Drive","GB","以官网为准","https://drive.google.com"),
    ("storage","iCloud","GB","每月","https://www.icloud.com"),
    ("api_quota","高德地图","次","以官网为准","https://console.amap.com"),
    ("api_quota","和风天气","次","以官网为准","https://console.qweather.com"),
    ("subscription","通用订阅会员","元","以官网为准",""),
]

def radar_template_entry(template_name, expires, quota=None):
    for cat, name, unit, reset, console in RADAR_TEMPLATES:
        if name == template_name:
            return {"category": cat, "name": name, "provider_name": name,
                    "unit": unit, "reset_cycle": reset, "console_url": console,
                    "expires": expires, "quota": quota, "quota_total": None,
                    "quota_remaining": quota, "action_hint": "", "note": "",
                    "api_key": "", "model": "", "tier": 2}
    raise KeyError(template_name)

def group_by_category(entries):
    groups = {}
    for e in entries:
        groups.setdefault(e.get("category", "other"), []).append(e)
    return groups

def _ics_escape(text):
    # RFC 5545 TEXT 转义：反斜杠、分号、逗号、换行，否则名称带这些字符会写坏 .ics
    return (str(text).replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\r\n", "\\n")
            .replace("\n", "\\n").replace("\r", "\\n"))

def _ics_fold(line):
    # RFC 5545：物理行不得超过 75 字节，长行以 CRLF + 空格折行；
    # 按字符累加字节数，不截断多字节 UTF-8 字符
    chunks, cur, limit = [], "", 75
    for ch in line:
        n = len(ch.encode("utf-8"))
        if len(cur.encode("utf-8")) + n > limit:
            chunks.append(cur)
            cur, limit = " ", 75
        cur += ch
    chunks.append(cur)
    return "\r\n".join(chunks)

def export_ics_text(entries, remind_days=(30, 7, 3, 1), now=None):
    # DTSTAMP 是 RFC 5545 对 VEVENT 的必填项，缺了部分日历应用会拒绝导入
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//free-token-manager//radar//CN"]
    for e in entries:
        exp = e.get("expires")
        if not exp:
            continue
        d = date.fromisoformat(exp)
        name = _ics_escape(e["name"])
        lines += ["BEGIN:VEVENT", f"UID:{name}-{exp}@free-token-manager",
                  f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"SUMMARY:{name} 免费额度到期"]
        for r in remind_days:
            lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"TRIGGER:-P{r}D",
                      f"DESCRIPTION:{name} {r}天后到期", "END:VALARM"]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_ics_fold(l) for l in lines) + "\r\n"

def cmd_templates():
    for cat, name, unit, reset, console in RADAR_TEMPLATES:
        print(f"{CATEGORY_LABELS[cat]} | {name} | 单位 {unit} | 重置 {reset} | {console or '-'}")
    print("用法: ftm add-template 模板名 到期日 [剩余额度]（额度以官网为准，模板不预填）")
    return 0

def cmd_add_template(template_name, expires, quota=None, path=CONFIG):
    parsed = parse_date(expires)
    entry = radar_template_entry(template_name, parsed.isoformat() if parsed else None,
                                 parse_quota(quota) if quota is not None else None)
    def mutate(data):
        if any(e.get("name") == entry["name"] for e in data["platforms"]):
            return False
        data["platforms"].append(entry)
        return True
    if not update_config(path, mutate):
        print(f"「{template_name}」已在账本里，未重复添加。")
        return 1
    print(f"已添加 {template_name}（{CATEGORY_LABELS[entry['category']]}），到期 {entry['expires'] or '未知'}。")
    return 0

def cmd_export_ics(out="ftm-radar.ics", path=CONFIG):
    data = load(path)
    text = export_ics_text(data["platforms"])
    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    n = text.count("BEGIN:VEVENT")
    print(f"已导出 {out}：{n} 个到期事件，到期前 30/7/3/1 天提醒，可导入手机日历。")
    return 0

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
    "stepfun": {"keywords": ["stepfun", "阶跃"],
                "balance_url": "https://api.stepfun.com/v1/accounts",
                "base_url": "https://api.stepfun.com/v1", "unit": "CNY"},
    "novita": {"keywords": ["novita"],
               "balance_url": "https://api.novita.ai/openapi/v1/billing/balance/detail",
               "base_url": "https://api.novita.ai/openai/v1", "unit": "USD"},
    "cohere": {"keywords": ["cohere"], "balance_url": "",
               "base_url": "https://api.cohere.ai/compatibility/v1", "unit": ""},
    # Cloudflare Workers AI 的接口地址带账号 ID，没有统一地址：
    # 认出平台是为了给清楚提示，base_url 需用户按自己账号填。
    "cloudflare": {"keywords": ["cloudflare"], "balance_url": "",
                   "base_url": "", "unit": ""},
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


def _validate_config(data, path):
    """结构校验：手改 config.json 改错时给出人话定位，而不是 traceback。"""
    if not isinstance(data, dict):
        raise ConfigError(f"{path} 内容不对：最外层应该是 {{...}} 对象。"
                          "改好或删掉它重新 ftm init（删前先备份，里面有密钥）。")
    platforms = data.setdefault("platforms", [])
    if not isinstance(platforms, list):
        raise ConfigError(f"{path} 里 platforms 应该是 [...] 列表。")
    if "webhook_url" in data and not isinstance(data["webhook_url"], str):
        raise ConfigError(f"{path} 里 webhook_url 应该是字符串。")
    if "usage_log" in data and not isinstance(data["usage_log"], list):
        raise ConfigError(f"{path} 里 usage_log 应该是 [...] 列表。")
    router = data.get("router")
    if router is not None:
        if not isinstance(router, dict):
            raise ConfigError(f"{path} 里 router 应该是 {{...}} 对象。")
        ref = router.get("reference_price_per_1k_tokens")
        if ref is not None and (isinstance(ref, bool)
                                or not isinstance(ref, (int, float))
                                or not math.isfinite(ref) or ref < 0):
            raise ConfigError(f"{path} 里 router.reference_price_per_1k_tokens "
                              "应该是非负数字（付费参照价，USD/千 token）。")
    for i, e in enumerate(platforms):
        where = f"{path} 第 {i + 1} 个平台"
        if not isinstance(e, dict):
            raise ConfigError(f"{where} 应该是 {{...}} 对象。")
        if not isinstance(e.get("name"), str) or not e["name"].strip():
            raise ConfigError(f"{where} 缺 name（平台名）。")
        where = f"{path} 里「{e['name']}」"
        # 雷达迁移：旧条目默认 ai_token，补统一字段，不丢原数据
        e.setdefault("category", "ai_token")
        if e["category"] not in CATEGORIES:
            raise ConfigError(f"{where} 的 category 应该是 {CATEGORIES} 之一。")
        e.setdefault("provider_name", e.get("provider","") or "")
        e.setdefault("quota_total", None)
        e.setdefault("quota_remaining", e.get("quota"))
        e.setdefault("reset_cycle", "")
        e.setdefault("action_hint", "")
        e.setdefault("console_url", "")
        e.setdefault("unit", "")
        if e["category"] != "ai_token":
            e["api_key"] = ""  # 非AI不存密钥
        q = e.get("quota")
        if q is not None and (isinstance(q, bool)
                              or not isinstance(q, (int, float))
                              or not math.isfinite(q) or q < 0):
            raise ConfigError(f"{where} 的 quota 应该是非负数字或 null，收到 {q!r}。")
        exp = e.get("expires")
        if exp == "-":  # 旧版网页看板曾把 "-" 原样存入，读时按未知处理救回配置
            e["expires"] = exp = None
        if exp is not None:
            if not isinstance(exp, str):
                raise ConfigError(f"{where} 的 expires 应该是 YYYY-MM-DD 或 null。")
            try:
                datetime.strptime(exp, "%Y-%m-%d")
            except ValueError:
                raise ConfigError(
                    f"{where} 的 expires 日期格式不对：{exp!r}，应为 YYYY-MM-DD。")
        tier = e.get("tier")
        if tier is not None and (isinstance(tier, bool)
                                 or tier not in (1, 2, 3)):
            raise ConfigError(f"{where} 的 tier 应该是 1（便宜/小模型）、2（标准）"
                              f"或 3（强模型），收到 {tier!r}。")
        price = e.get("price_per_1k_tokens")
        if price is not None and (isinstance(price, bool)
                                  or not isinstance(price, (int, float))
                                  or not math.isfinite(price) or price < 0):
            raise ConfigError(f"{where} 的 price_per_1k_tokens 应该是非负数字"
                              "（实际单价 USD/千 token，免费额度填 0 或不填）。")
        for field in ("api_key", "model", "unit", "base_url", "provider", "note"):
            if field in e and e[field] is not None and not isinstance(e[field], str):
                raise ConfigError(f"{where} 的 {field} 应该是字符串。")
    return data


def load(path=CONFIG):
    if not os.path.exists(path):
        return {"platforms": []}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"{path} 不是合法 JSON（第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}）。"
            "改好那一行再跑；不要直接删，里面可能有你的密钥。")
    except OSError as exc:
        raise ConfigError(f"读不了 {path}：{exc}")
    return _validate_config(data, path)


def _save_unlocked(data, path=CONFIG):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    # config.json 里有 api_key：临时文件先收紧到 0600 再替换，避免同机其他用户可读
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.replace(tmp, path)


def save(data, path=CONFIG):
    with config_lock(path):
        _save_unlocked(data, path)


def update_config(path, mutator):
    """锁内重读-修改-写回：改的是磁盘上最新配置，不覆盖别人刚写的修改。
    mutator(data) 的返回值透传；抛异常则不写回。"""
    with config_lock(path):
        data = load(path)
        result = mutator(data)
        _save_unlocked(data, path)
        return result


def parse_quota(s):
    """额度必须是非负有限数字；'-' 表示未填。"""
    if s == "-":
        return None
    try:
        q = float(s)
    except (TypeError, ValueError):
        raise ValueError(f"额度应该是数字（或 - 表示未填），收到 {s!r}")
    if not math.isfinite(q) or q < 0:
        raise ValueError(f"额度必须是非负数字，收到 {s!r}")
    return int(q) if q == int(q) else q


def parse_date(s):
    if not s or s == "-":
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValueError(f"到期日格式应为 YYYY-MM-DD（或 - 表示未知），收到 {s!r}")


def days_left(entry, today=None):
    d = parse_date(entry.get("expires"))
    if d is None:
        return None
    return (d - (today or date.today())).days


def fmt_amount(v):
    if v is None or v == "" or isinstance(v, bool):
        return "未填"
    if isinstance(v, (int, float)) and v >= 10000:
        text = f"{v / 10000:.1f}".rstrip("0").rstrip(".")
        return f"{text}万"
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


def unit_of(entry):
    """条目的额度单位：条目自带 unit 优先，其次已知平台的单位，都没有标未标注。
    不同单位（USD / CNY / token 数）不强行换算，避免编造汇率。"""
    if entry.get("unit"):
        return str(entry["unit"])
    provider = provider_of(entry)
    if provider and PROVIDERS[provider]["unit"]:
        return PROVIDERS[provider]["unit"]
    return "未标注单位"


def cmd_init(path=CONFIG):
    if os.path.exists(path):
        print(f"{path} 已存在，不覆盖。")
        return 1
    data = {"webhook_url": "",
            "platforms": [{"name": n, "quota": None, "expires": None, "api_key": "",
                           "model": "", "tier": 2,
                           "note": TEMPLATE_NOTES.get(n, "")} for n in TEMPLATES]}
    save(data, path)
    print(f"已生成 {path}，把各平台剩余额度和到期日填进去，然后运行: ftm list（或 python3 ftm.py list）")
    return 0



def cmd_radar(path=CONFIG, today=None, category=None):
    data = load(path)
    rows = [e for e in data["platforms"] if not category or e.get("category","ai_token")==category]
    def urgency(e):
        left = days_left(e, today)
        if left is None: return (4, 9999)
        if left < 0: return (0, left)
        if left <= 3: return (1, left)
        if left <= 7: return (2, left)
        if left <= 30: return (3, left)
        return (4, left)
    rows.sort(key=urgency)
    if not rows:
        print("雷达暂无条目。")
        return 0
    for e in rows:
        left = days_left(e, today)
        tag = "已过期" if left is not None and left<0 else (f"{left}天" if left is not None else "无到期日")
        print(f"[{tag}] {e.get('category','ai_token')} {e.get('name','')} 服务商={e.get('provider_name') or '-'} 剩余={fmt_amount(e.get('quota_remaining', e.get('quota')))} {e.get('unit') or ''} 到期={e.get('expires') or '-'} 重置={e.get('reset_cycle') or '-'} 动作={e.get('action_hint') or '-'} 控制台={e.get('console_url') or '-'}")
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
    # 按单位分组展示：同单位才合计，不同单位不换算、不混加
    groups = {}
    for e in rows:
        groups.setdefault(unit_of(e), []).append(e)
    for unit in sorted(groups, key=lambda u: ([CATEGORY_LABELS[c] for c in CATEGORIES].index(u.split(" · ")[0]) if u.split(" · ")[0] in CATEGORY_LABELS.values() else 99, u)):
        members = groups[unit]
        total = sum(e["quota"] for e in members
                    if isinstance(e.get("quota"), (int, float))
                    and not isinstance(e.get("quota"), bool))
        print(f"\n【{unit}】共 {len(members)} 个平台，已填额度合计 {fmt_amount(total)} {unit}"
              if unit != "未标注单位" else
              f"\n【未标注单位】共 {len(members)} 个平台（额度单位不明，不合计）")
        print(f"{'平台':<24}{'剩余额度':<18}{'到期':<14}状态")
        print("-" * 76)
        for e in members:
            quota = fmt_amount(e.get("quota"))
            if e.get("quota") is not None and unit != "未标注单位":
                quota = f"{quota} {unit}"
            print(f"{e.get('name',''):<24}{quota:<18}{(e.get('expires') or '-'):<14}{status(e, today)}")
    return 0


def cmd_add(name, quota, expires, path=CONFIG, category="ai_token"):
    q = parse_quota(quota)
    parsed = parse_date(expires)  # 校验格式并统一成 YYYY-MM-DD
    expires_iso = parsed.isoformat() if parsed else None
    def mutate(data):
        if any(e.get("name") == name for e in data["platforms"]):
            return False
        if category not in CATEGORIES:
            return False
        data["platforms"].append({"name": name, "quota": q, "quota_remaining": q,
                                  "quota_total": None, "category": category,
                                  "provider_name": "", "reset_cycle": "",
                                  "action_hint": "", "console_url": "",
                                  "expires": expires_iso,
                                  "api_key": "", "model": "", "tier": 2, "note": ""})
        return True
    if not update_config(path, mutate):
        print(f"「{name}」已存在，用 update 改额度。")
        return 1
    print(f"已添加 {name}：额度 {fmt_amount(q)}，到期 {expires_iso or '-'}")
    return 0


def cmd_update(name, quota, path=CONFIG, expires=None):
    q = parse_quota(quota)
    expires_iso = None
    if expires is not None:
        parsed = parse_date(expires)  # 校验格式并统一成 YYYY-MM-DD
        expires_iso = parsed.isoformat() if parsed else None
    def mutate(data):
        for e in data["platforms"]:
            if e.get("name") == name:
                e["quota"] = q
                e["quota_remaining"] = q
                if expires is not None:
                    e["expires"] = expires_iso
                return True
        return False
    if not update_config(path, mutate):
        print(f"没找到「{name}」，先用 add 添加。")
        return 1
    print(f"已更新 {name}：剩余额度 {fmt_amount(q)}"
          + (f"，到期 {expires_iso or '-'}" if expires is not None else ""))
    return 0


def cmd_remove(name, path=CONFIG):
    def mutate(data):
        before = len(data["platforms"])
        data["platforms"] = [e for e in data["platforms"] if e.get("name") != name]
        return len(data["platforms"]) != before
    if not update_config(path, mutate):
        print(f"没找到「{name}」。")
        return 1
    print(f"已删除 {name}。")
    return 0


def _is_ai(e):
    return e.get("category", "ai_token") == "ai_token"


def pick(data, today=None):
    """先用快过期的：有额度、未过期、到期日最近的优先；都无到期日则额度多的优先。"""
    cands = []
    for e in data["platforms"]:
        if not _is_ai(e):
            continue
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


def remind_lines(data, today=None, within=3):
    """N 天内要过期的提醒行（简洁纯文本，适合定时任务直接转发）。"""
    if within < 0:
        raise ValueError(f"天数不能为负，收到 {within}")
    hits = []
    for e in data["platforms"]:
        left = days_left(e, today)
        if left is not None and 0 <= left <= within and e.get("quota"):
            hits.append((left, e))
    lines = []
    for left, e in sorted(hits, key=lambda h: h[0]):
        when = "今天" if left == 0 else f"{left} 天后"
        unit = unit_of(e)
        amount = fmt_amount(e.get("quota"))
        if unit != "未标注单位":
            amount = f"{amount} {unit}"
        lines.append(f"⚠ {e['name']} 剩 {amount}，{when}过期（{e.get('expires')}），赶紧用掉。")
    return lines


def post_webhook(url, text, timeout=15):
    """把提醒文本 POST 到用户自填的 webhook（JSON {"text": ...}，兼容多数机器人）。"""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"webhook_url 不是合法的 http(s) 地址：{url!r}")
    body = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read(65536)  # 只确认送达，不把对方响应整包读进内存
    return True


def cmd_remind(path=CONFIG, today=None, within=3, quiet=False,
               webhook=False, poster=post_webhook):
    data = load(path)
    lines = remind_lines(data, today, within)
    if not lines:
        if not quiet:
            print(f"{within} 天内没有要过期的额度。")
        return 0
    text = "\n".join(lines)
    print(text)
    if webhook:
        url = (data.get("webhook_url") or "").strip()
        if not url:
            print("config.json 里 webhook_url 是空的，没发通知（填了才发，默认关）。")
            return 0
        try:
            poster(url, text)
            print("已发 webhook 通知。")
        except Exception as exc:
            print(f"webhook 发送失败：{exc}")
            return 1
    return 0


class _StripAuthRedirect(urllib.request.HTTPRedirectHandler):
    """重定向到别的域名时摘掉 Authorization，避免密钥被带去第三方。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None and (
                urllib.parse.urlparse(newurl).netloc !=
                urllib.parse.urlparse(req.full_url).netloc or
                (urllib.parse.urlparse(req.full_url).scheme == "https" and
                 urllib.parse.urlparse(newurl).scheme != "https")):
            new_req.remove_header("Authorization")
        return new_req


def _check_key_url(url):
    parsed = urllib.parse.urlparse(url)
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
        raise ValueError(f"接口地址必须是 https（本机调试可用 http://127.0.0.1），收到 {url!r}")


def fetch_json(url, api_key, payload=None, timeout=20):
    """带 Bearer 密钥请求 JSON。payload 为 None 时 GET，否则 POST。
    密钥只走 https（本机 localhost 调试除外），拒绝明文 http 把密钥裸发出去。"""
    _check_key_url(url)
    headers = {"Authorization": f"Bearer {api_key}",
               "Content-Type": "application/json"}
    body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=body, headers=headers)
    opener = urllib.request.build_opener(_StripAuthRedirect)
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("平台响应过大（超过 4MB），已放弃解析")
    return json.loads(raw.decode("utf-8"))


def parse_sse_line(line):
    """解析一行 SSE：返回 (增量文本, usage 或 None)；非数据行返回 None。
    兼容 OpenAI 风格 choices[].delta.content 与部分平台的 message.content。"""
    if isinstance(line, bytes):
        line = line.decode("utf-8", "replace")
    line = line.strip()
    if not line.startswith("data:"):
        return None
    payload = line[5:].strip()
    if payload == "[DONE]":
        return ("", None)
    try:
        data = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    text = ""
    choices = data.get("choices") or []
    if choices and isinstance(choices[0], dict):
        delta = choices[0].get("delta") or choices[0].get("message") or {}
        if isinstance(delta, dict) and isinstance(delta.get("content"), str):
            text = delta["content"]
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
    if choices and isinstance(choices[0], dict):
        delta = choices[0].get("delta") or choices[0].get("message") or {}
        if isinstance(delta, dict) and delta.get("tool_calls"):
            usage = dict(usage or {}, _tool_calls=delta["tool_calls"])
    return (text, usage)


def fetch_stream(url, api_key, payload=None, timeout=60):
    """流式请求：逐段 yield (增量文本, usage 或 None)。密钥规则同 fetch_json。"""
    _check_key_url(url)
    body = json.dumps(dict(payload or {}, stream=True)).encode()
    req = urllib.request.Request(url, data=body, headers={
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream"})
    opener = urllib.request.build_opener(_StripAuthRedirect)
    total = 0
    with opener.open(req, timeout=timeout) as resp:
        for raw in resp:
            total += len(raw)
            if total > 16 * 1024 * 1024:
                raise ValueError("平台流式响应过大（超过 16MB），已中断")
            parsed = parse_sse_line(raw)
            if parsed is not None:
                yield parsed


class StreamInterrupted(Exception):
    """流式输出中途断掉且已有部分内容：不换家重答，避免重复输出。"""
    def __init__(self, partial, cause):
        super().__init__(f"流式输出中断：{cause}")
        self.partial = partial


def parse_balance(provider, data):
    """从各平台查余额接口的返回里取剩余额度，取不到返回 None（不编造）。
    负数、NaN、无穷大、布尔值一律当没取到，不写坏额度。"""
    if not isinstance(data, dict):
        return None
    try:
        v = None
        if provider == "openrouter":
            v = (data.get("data") or {}).get("limit_remaining")
        elif provider == "deepseek":
            infos = data.get("balance_infos") or []
            # 多币种时优先人民币那条，避免把美元余额标成 CNY
            chosen = next((i for i in infos if isinstance(i, dict)
                           and i.get("currency") == "CNY"),
                          infos[0] if infos else None)
            v = chosen.get("total_balance") if isinstance(chosen, dict) else None
        elif provider == "siliconflow":
            d = data.get("data") or {}
            v = d.get("totalBalance", d.get("balance"))
        elif provider == "moonshot":
            v = (data.get("data") or {}).get("available_balance")
        elif provider == "stepfun":
            v = data.get("balance")
        elif provider == "novita":
            # 官方文档：金额是字符串，单位 1/10000 USD
            raw = data.get("availableBalance")
            v = float(raw) / 10000 if raw is not None else None
        if v is None or isinstance(v, bool):
            return None
        balance = float(v)
    except (TypeError, ValueError, KeyError, AttributeError):
        return None
    if not math.isfinite(balance) or balance < 0:
        return None
    return balance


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
    ok = errors = 0
    for e in data["platforms"]:
        if not _is_ai(e):
            continue
        state, msg = sync_entry(e, fetcher)
        mark = {"ok": "✓", "skip": "-", "error": "✗"}[state]
        print(f"{mark} {e.get('name','')}：{msg}")
        ok += state == "ok"
        errors += state == "error"
    if ok:
        # 网络查询期间别人可能改了配置：只把查到的余额合并回最新配置
        synced = {e["name"]: (e.get("quota"), e.get("unit"), e.get("synced_at"))
                  for e in data["platforms"] if e.get("synced_at")}
        def merge(fresh):
            for e in fresh["platforms"]:
                if e.get("name") in synced:
                    e["quota"], e["unit"], e["synced_at"] = synced[e["name"]]
        update_config(path, merge)
    print(f"同步完成：{ok} 个平台更新了余额"
          + (f"，{errors} 个查询失败。" if errors else "。"))
    return 1 if errors else 0  # 定时任务能靠退出码发现失败


def _chat_endpoint(entry):
    provider = provider_of(entry)
    base = entry.get("base_url") or (PROVIDERS[provider]["base_url"] if provider else "")
    if not base:
        raise ValueError(f"「{entry.get('name')}」不知道接口地址，在 config.json 里填 base_url")
    if not entry.get("api_key"):
        raise ValueError(f"「{entry.get('name')}」没填 api_key")
    if not entry.get("model"):
        raise ValueError(f"「{entry.get('name')}」没填 model（模型名）")
    return base.rstrip("/") + "/chat/completions"


def ask_messages(entry, messages, fetcher=fetch_json):
    """用一个条目的 OpenAI 兼容接口发多轮消息，返回 (回复文本, usage 或 None)。"""
    data = fetcher(_chat_endpoint(entry), entry["api_key"],
                   {"model": entry["model"], "messages": list(messages)})
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ValueError(f"「{entry.get('name')}」返回格式不对，没找到回复内容")
    if not isinstance(content, str) or not content:
        raise ValueError(f"「{entry.get('name')}」返回了空回复")
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
    return content, usage


def ask_messages_stream(entry, messages, streamer=fetch_stream, on_delta=None):
    """流式版 ask_messages：增量回调 on_delta(text)，返回 (全文, usage 或 None)。
    还没出字就失败 -> 原样抛错（上层可换家）；已出字后中断 -> StreamInterrupted。"""
    parts, usage = [], None
    try:
        for text, u in streamer(_chat_endpoint(entry), entry["api_key"],
                                {"model": entry["model"],
                                 "messages": list(messages)}):
            if u:
                usage = u
            if text:
                parts.append(text)
                if on_delta:
                    on_delta(text)
    except Exception as exc:
        if parts:
            raise StreamInterrupted("".join(parts), exc)
        raise
    content = "".join(parts)
    if not content:
        raise ValueError(f"「{entry.get('name')}」返回了空回复")
    return content, usage


def ask_entry(entry, question, fetcher=fetch_json):
    """单问一答（ask 命令用），内部走 ask_messages。"""
    return ask_messages(entry, [{"role": "user", "content": question}], fetcher)


HARD_HINTS = ("证明", "推导", "数学", "代码", "调试", "debug", "架构", "论文",
              "复杂", "分析", "设计", "算法", "翻译整", "写一篇", "方案",
              "prove", "derive", "algorithm", "architecture", "essay")


def estimate_difficulty(text):
    """粗判难度：命中难题关键词或很长 -> hard；短问句 -> easy；其余 normal。
    只是选平台的启发式，ask --hard/--easy 可手动覆盖。"""
    t = (text or "").lower()
    if len(t) > 500 or any(h in t for h in HARD_HINTS):
        return "hard"
    if len(t) <= 80:
        return "easy"
    return "normal"


def tier_of(entry):
    t = entry.get("tier")
    return t if t in (1, 2, 3) else 2


def ask_candidates(data, today=None, difficulty=None):
    """能调用的平台按先过期顺序排好：填了 api_key 和 model、未过期、额度没用完。
    额度未填（None）也算能用——很多免费平台按速率限流、没有余额数字，
    不能因为没填额度就把它们排除；同到期日时已知额度的排前面。"""
    cands = [e for e in data["platforms"]
             if _is_ai(e) and e.get("api_key") and e.get("model")
             and e.get("quota") != 0
             and (days_left(e, today) is None or days_left(e, today) >= 0)]
    def expiry_key(e):
        left = days_left(e, today)
        return (left is None, left if left is not None else 0,
                e.get("quota") is None, -(e.get("quota") or 0))
    if difficulty == "easy":
        # 简单问题：先便宜/小模型（tier 低），同 tier 先用快过期的
        return sorted(cands, key=lambda e: (tier_of(e),) + expiry_key(e))
    if difficulty == "hard":
        # 难题：先强模型（tier 高），同 tier 先用快过期的
        return sorted(cands, key=lambda e: (-tier_of(e),) + expiry_key(e))
    return sorted(cands, key=expiry_key)


def reference_price(data):
    ref = (data.get("router") or {}).get("reference_price_per_1k_tokens")
    if isinstance(ref, (int, float)) and not isinstance(ref, bool) \
            and math.isfinite(ref) and ref >= 0:
        return float(ref)
    return DEFAULT_REFERENCE_PRICE_PER_1K


def price_of(entry):
    """条目实际单价（USD/千 token）：不填按免费额度 0 算。"""
    p = entry.get("price_per_1k_tokens")
    if isinstance(p, (int, float)) and not isinstance(p, bool) \
            and math.isfinite(p) and p >= 0:
        return float(p)
    return 0.0


def estimate_saving(data, entry, total_tokens):
    """省钱估算：若走付费参照价本应花的钱 - 实际花的钱。
    免费额度实际价 0，即全省。token 未知返回 (None, None)，不编造。"""
    if not isinstance(total_tokens, (int, float)) \
            or isinstance(total_tokens, bool) or total_tokens < 0:
        return None, None
    units = total_tokens / 1000.0
    cost = round(units * price_of(entry), 6)
    saved = round(units * (reference_price(data) - price_of(entry)), 6)
    return saved, cost


def record_usage(data, entry, usage, via=None, attempts=None, reason=None,
                 difficulty=None):
    """记一条用量（ask/chat/route 共用）。usage 缺失记未知（None），不编造。
    route 额外记选家日志字段：via/attempts（试过哪几家）/reason（为什么选它）。"""
    rec = {"time": datetime.now().isoformat(timespec="seconds"),
           "platform": entry.get("name", ""), "model": entry.get("model", ""),
           "prompt_tokens": None, "completion_tokens": None, "total_tokens": None,
           "saved_estimate": None, "cost_estimate": None}
    if via:
        rec["via"] = via
    if attempts:
        rec["attempts"] = list(attempts)
    if reason:
        rec["reason"] = reason
    if difficulty:
        rec["difficulty"] = difficulty
    if usage:
        for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
            v = usage.get(k)
            if isinstance(v, (int, float)) and math.isfinite(v):
                rec[k] = int(v)
        if rec["total_tokens"] is None and rec["prompt_tokens"] is not None \
                and rec["completion_tokens"] is not None:
            rec["total_tokens"] = rec["prompt_tokens"] + rec["completion_tokens"]
    rec["saved_estimate"], rec["cost_estimate"] = estimate_saving(
        data, entry, rec["total_tokens"])
    log = data.setdefault("usage_log", [])
    log.append(rec)
    del log[:-1000]  # 只留最近 1000 条，别让 config.json 无限长大
    return rec


def _record_usage_merged(path, entry, usage, **kw):
    """把用量合并进磁盘最新配置（模型调用期间 web 改的额度不被覆盖）。"""
    try:
        update_config(path, lambda fresh: record_usage(fresh, entry, usage, **kw))
    except ConfigError:
        pass  # 配置被改坏时不因记账失败丢掉已拿到的回答


def cmd_ask(question, path=CONFIG, today=None, fetcher=fetch_json,
            stream=False, streamer=fetch_stream, difficulty=None, out=None):
    data = load(path)
    difficulty = difficulty or estimate_difficulty(question)
    cands = ask_candidates(data, today, difficulty)
    if not cands:
        print("没有能调用的平台：请在 config.json 里给至少一个平台填 api_key 和 model，"
              "并确保它额度没用完、没过期。")
        return 1
    emit = out or (lambda t: sys.stdout.write(t))
    failures = []
    for e in cands:
        try:
            if stream:
                emit(f"用 {e['name']}（{e['model']}，{status(e, today)}）回答：\n\n")
                content, usage = ask_messages_stream(
                    e, [{"role": "user", "content": question}], streamer,
                    on_delta=lambda t: (emit(t), sys.stdout.flush()
                                        if out is None else None))
                emit("\n")
            else:
                content, usage = ask_entry(e, question, fetcher)
        except StreamInterrupted as exc:
            _record_usage_merged(path, e, None)
            print(f"\n✗ {e['name']} {exc}（已输出部分保留，不换家重答以免重复）")
            return 1
        except Exception as exc:
            failures.append(f"{e['name']}：{exc}")
            print(f"✗ {e['name']} 调用失败（{exc}），换下一家…")
            continue
        _record_usage_merged(path, e, usage)
        if not stream:
            print(f"用 {e['name']}（{e['model']}，{status(e, today)}）回答：\n")
            print(content)
        return 0
    print("全部平台都调用失败：")
    for f in failures:
        print(f"  - {f}")
    return 1


CHAT_MAX_MESSAGES = 20      # 上下文最多保留条数（system 不算）
CHAT_MAX_CHARS = 20000      # 上下文总字符上限，超了从最旧的开始丢


def trim_messages(messages, max_messages=CHAT_MAX_MESSAGES,
                  max_chars=CHAT_MAX_CHARS):
    """自动截断上下文：保留 system（若有）与最近对话，成对丢最旧的问答，
    避免长聊把 token 烧光或超模型上下文。"""
    msgs = list(messages)
    head = msgs[:1] if msgs and msgs[0].get("role") == "system" else []
    body = msgs[len(head):]
    while body and (len(body) > max_messages
                    or sum(len(m.get("content") or "") for m in body) > max_chars):
        # 优先成对丢（user+assistant），只剩一条时也丢
        del body[:2 if len(body) > 1 else 1]
    return head + body


def chat_turn(data, messages, today=None, fetcher=fetch_json,
              stream=False, streamer=fetch_stream, on_delta=None):
    """连续对话的一轮：按难度选平台、失败换家不丢上下文。
    成功返回 (回复文本, 用的条目, 是否中途中断)；全部失败返回 (None, 失败列表, False)。"""
    last_user = next((m["content"] for m in reversed(messages)
                      if m.get("role") == "user"), "")
    difficulty = estimate_difficulty(last_user)
    failures = []
    for e in ask_candidates(data, today, difficulty):
        try:
            if stream:
                content, usage = ask_messages_stream(e, messages, streamer,
                                                     on_delta)
            else:
                content, usage = ask_messages(e, messages, fetcher)
        except StreamInterrupted as exc:
            record_usage(data, e, None)
            return exc.partial, e, True
        except Exception as exc:
            failures.append(f"{e['name']}：{exc}")
            continue
        record_usage(data, e, usage)
        return content, e, False
    return None, failures, False


def cmd_chat(path=CONFIG, today=None, fetcher=fetch_json,
             input_fn=input, print_fn=print,
             stream=False, streamer=fetch_stream, out=None):
    data = load(path)
    if not ask_candidates(data, today):
        print_fn("没有能调用的平台：请在 config.json 里给至少一个平台填 api_key 和 model，"
                 "并确保它额度没用完、没过期。")
        return 1
    print_fn("连续对话开始：按难度选平台用免费额度，失败自动换家、上下文不丢"
             "（太长会自动截断最旧的）。输入 /clear 清空上下文，/exit 或 /quit 退出。")
    messages = []
    while True:
        try:
            line = input_fn("你> ").strip()
        except (EOFError, KeyboardInterrupt):
            print_fn()
            break
        if not line:
            continue
        if line in ("/exit", "/quit", "退出"):
            break
        if line == "/clear":
            messages = []
            print_fn("上下文已清空。")
            continue
        messages.append({"role": "user", "content": line})
        messages = trim_messages(messages)
        emit = out or (lambda t: sys.stdout.write(t))
        streamed = []
        def on_delta(t):
            if not streamed:
                emit("答> ")
            streamed.append(t)
            emit(t)
            if out is None:
                sys.stdout.flush()
        content, used, interrupted = chat_turn(
            data, messages, today, fetcher, stream=stream,
            streamer=streamer, on_delta=on_delta if stream else None)
        if content is None:
            messages.pop()  # 这轮没答上，不污染上下文
            print_fn("全部平台都调用失败：")
            for f in used:
                print_fn(f"  - {f}")
            continue
        messages.append({"role": "assistant", "content": content})
        messages = trim_messages(messages)
        # 只把本轮用量记录合并回最新配置，不覆盖期间 web 改的额度
        new_rec = (data.get("usage_log") or [None])[-1]
        if new_rec:
            def merge(fresh, rec=new_rec):
                log = fresh.setdefault("usage_log", [])
                log.append(rec)
                del log[:-1000]
            try:
                update_config(path, merge)
            except ConfigError:
                pass
        if stream:
            emit("\n")
            if interrupted:
                print_fn(f"（{used['name']} 流式中断，以上为已输出部分）")
        else:
            print_fn(f"{used['name']}> {content}")
    return 0


# ---------- AI 成本路由器（ftm route） ----------
# 本地 OpenAI 兼容代理：工具把 base_url 改成 http://127.0.0.1:8766/v1，
# model 写 auto，路由器按策略选家转发，失败自动换下一家。
# 密钥只从 config.json 读、只发给所属平台（https、重定向跨域摘密钥，
# 沿用 fetch_json/fetch_stream 的规则）；日志不打印密钥与请求正文。

_ROUTE_COOLDOWN = {}  # 平台名 -> 冷却截止时间戳（限流/额度空后暂时跳过）


def route_candidates(data, today=None, difficulty=None, now=None):
    """路由器选家顺序。默认：快过期免费优先，同到期便宜优先，再低 tier；
    难题（difficulty=hard 或 strategy=strong）：强模型 tier 高优先，同 tier 快过期优先；
    strategy=cheap：便宜优先，同价快过期优先。冷却中的平台跳过；
    全部在冷却时不跳过（宁可试一家也不直接报错）。"""
    cands = [e for e in data["platforms"]
             if _is_ai(e) and e.get("api_key") and e.get("model")
             and e.get("quota") != 0
             and (days_left(e, today) is None or days_left(e, today) >= 0)]
    now = now if now is not None else datetime.now().timestamp()
    awake = [e for e in cands if _ROUTE_COOLDOWN.get(e.get("name"), 0) <= now]
    if awake:
        cands = awake
    strategy = str((data.get("router") or {}).get("strategy") or "expiry").lower()
    def expiry(e):
        left = days_left(e, today)
        return (left is None, left if left is not None else 0)
    if difficulty == "hard" or strategy == "strong":
        return sorted(cands, key=lambda e: (-tier_of(e),) + expiry(e)
                      + (price_of(e),))
    if strategy == "cheap":
        return sorted(cands, key=lambda e: (price_of(e),) + expiry(e)
                      + (tier_of(e),))
    return sorted(cands, key=lambda e: expiry(e) + (price_of(e), tier_of(e)))


def _route_reason(entry, today=None, difficulty=None):
    left = days_left(entry, today)
    if difficulty == "hard":
        return f"难题强模型 tier{tier_of(entry)}"
    if left is not None and left <= 7:
        return f"快过期（{left} 天）先用"
    if price_of(entry) == 0:
        return "免费额度优先"
    return "便宜优先"


def _cooldown_seconds(data):
    v = (data.get("router") or {}).get("cooldown_seconds")
    if isinstance(v, (int, float)) and not isinstance(v, bool) \
            and math.isfinite(v) and v >= 0:
        return float(v)
    return 60.0


def _maybe_cooldown(data, entry, status, message):
    """限流（429）或额度用完类错误：冷却一段时间，期间选家跳过它。"""
    text = str(message or "").lower()
    if status in (402, 403, 429) or any(k in text for k in
                            ("rate limit", "quota", "insufficient", "额度", "限流")):
        _ROUTE_COOLDOWN[entry.get("name")] = \
            datetime.now().timestamp() + _cooldown_seconds(data)


def upstream_post(entry, payload, timeout=120):
    """转发到一家平台，返回 (HTTP 状态, 响应 dict)。错误响应也解析成 dict
    交给上层决定换家；网络错误抛异常。密钥规则同 fetch_json。"""
    url = _chat_endpoint(entry)
    _check_key_url(url)
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={
        "Authorization": f"Bearer {entry['api_key']}",
        "Content-Type": "application/json"})
    opener = urllib.request.build_opener(_StripAuthRedirect)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(4 * 1024 * 1024 + 1)
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read(65536)
        status = exc.code
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("平台响应过大（超过 4MB），已放弃解析")
    try:
        body = json.loads(raw.decode("utf-8"))
    except ValueError:
        body = {"error": {"message": raw.decode("utf-8", "replace")[:500]}}
    return status, body if isinstance(body, dict) else {"data": body}


def _error_message(body, status):
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict) and err.get("message"):
        return str(err["message"])[:300]
    return f"HTTP {status}"


def route_chat(data, payload, today=None, fetcher=upstream_post, hard=False):
    """非流式路由一轮：按策略逐家转发，失败换下一家。
    返回 (HTTP 状态, 响应 dict, 用的条目或 None, 试过的平台名列表)。
    成功时把用量+省钱估算+选家日志记进 data（调用方负责落盘合并）。"""
    messages = payload.get("messages")
    last_user = ""
    if isinstance(messages, list):
        last_user = next((str(m.get("content") or "") for m in reversed(messages)
                          if isinstance(m, dict) and m.get("role") == "user"), "")
    difficulty = "hard" if hard else estimate_difficulty(last_user)
    cands = route_candidates(data, today, difficulty)
    # 客户端点名了某家的模型：那家排第一，失败仍自动换家
    wanted = str(payload.get("model") or "auto")
    if wanted not in ("", "auto"):
        cands.sort(key=lambda e: 0 if e.get("model") == wanted else 1)
    if not cands:
        return 503, {"error": {"message": "没有能调用的平台：请在 config.json "
                                "里给至少一个平台填 api_key 和 model，"
                                "并确保额度没用完、没过期。",
                                "type": "no_provider", "code": "no_provider"}}, None, []
    attempts, failures = [], []
    for e in cands:
        attempts.append(e.get("name", ""))
        fwd = dict(payload, model=e["model"])
        fwd.pop("stream", None)
        try:
            status, body = fetcher(e, fwd)
        except Exception as exc:
            failures.append(f"{e.get('name')}：{exc}")
            _maybe_cooldown(data, e, None, exc)
            continue
        if 200 <= status < 300 and body.get("choices"):
            usage = body.get("usage") if isinstance(body.get("usage"), dict) else None
            record_usage(data, e, usage, via="route", attempts=attempts,
                         reason=_route_reason(e, today, difficulty),
                         difficulty=difficulty)
            body.setdefault("model", e["model"])
            return 200, body, e, attempts
        msg = _error_message(body, status)
        failures.append(f"{e.get('name')}：{msg}")
        _maybe_cooldown(data, e, status, msg)
    return 502, {"error": {"message": "全部平台都调用失败：" + "；".join(failures),
                            "type": "all_providers_failed",
                            "code": "all_providers_failed"}}, None, attempts


def make_route_server(port=8766, path=CONFIG, fetcher=upstream_post,
                      streamer=fetch_stream, hard=False):
    """建路由器 HTTP 服务（只绑 127.0.0.1）。fetcher/streamer 可注入便于测试。"""
    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _host_ok(self):
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            return host in ("127.0.0.1", "localhost", "[::1]")

        def _origin_ok(self):
            origin = self.headers.get("Origin") or ""
            if not origin:
                return True
            host = urllib.parse.urlparse(origin).hostname or ""
            return host in ("127.0.0.1", "localhost", "::1")

        def _token_ok(self, data):
            token = str((data.get("router") or {}).get("token") or "")
            if not token:
                return True  # 本地令牌可选：没配就不验（只绑本机）
            auth = self.headers.get("Authorization") or ""
            return secrets.compare_digest(auth, f"Bearer {token}")

        def do_GET(self):
            if not self._host_ok() or not self._origin_ok():
                self._send_json({"error": {"message": "forbidden"}}, 403)
                return
            route = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
            try:
                data = load(path)
            except ConfigError as exc:
                self._send_json({"error": {"message": str(exc)}}, 500)
                return
            if not self._token_ok(data):
                self._send_json({"error": {"message": "unauthorized"}}, 401)
                return
            if route in ("/v1/models", "/models"):
                models = [{"id": "auto", "object": "model",
                           "owned_by": "free-token-manager"}]
                seen = {"auto"}
                for e in route_candidates(data):
                    if e["model"] not in seen:
                        seen.add(e["model"])
                        models.append({"id": e["model"], "object": "model",
                                       "owned_by": e.get("name", "")})
                self._send_json({"object": "list", "data": models})
            elif route in ("/", "/health", "/v1"):
                self._send_json({"ok": True, "service": "ftm route",
                                 "version": VERSION})
            else:
                self._send_json({"error": {"message": "not found"}}, 404)

        def do_POST(self):
            if not self._host_ok() or not self._origin_ok():
                self._send_json({"error": {"message": "forbidden"}}, 403)
                return
            route = urllib.parse.urlparse(self.path).path.rstrip("/")
            if route not in ("/v1/chat/completions", "/chat/completions"):
                self._send_json({"error": {"message": "not found"}}, 404)
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 < length <= 1024 * 1024:
                self._send_json({"error": {"message": "request too large"}}, 413)
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except ValueError:
                self._send_json({"error": {"message": "请求不是合法 JSON"}}, 400)
                return
            if not isinstance(payload, dict) \
                    or not isinstance(payload.get("messages"), list) \
                    or not payload["messages"]:
                self._send_json({"error": {"message": "messages 不能为空"}}, 400)
                return
            try:
                data = load(path)
            except ConfigError as exc:
                self._send_json({"error": {"message": str(exc)}}, 500)
                return
            if not self._token_ok(data):
                self._send_json({"error": {"message": "unauthorized"}}, 401)
                return
            if payload.get("stream"):
                self._stream(data, payload)
                return
            status, body, used, attempts = route_chat(
                data, payload, fetcher=fetcher, hard=hard)
            if used is not None:
                rec = (data.get("usage_log") or [None])[-1]
                if rec:
                    def merge(fresh, rec=rec):
                        log = fresh.setdefault("usage_log", [])
                        log.append(rec)
                        del log[:-1000]
                    try:
                        update_config(path, merge)
                    except ConfigError:
                        pass
            self._send_json(body, status)

        def _stream(self, data, payload):
            """流式透传：没出字失败自动换家；已出字中途断保留已输出、不重答。"""
            last_user = next((str(m.get("content") or "")
                              for m in reversed(payload["messages"])
                              if isinstance(m, dict) and m.get("role") == "user"), "")
            difficulty = "hard" if hard else estimate_difficulty(last_user)
            cands = route_candidates(data, difficulty=difficulty)
            wanted = str(payload.get("model") or "auto")
            if wanted not in ("", "auto"):
                cands.sort(key=lambda e: 0 if e.get("model") == wanted else 1)
            attempts, failures = [], []
            for e in cands:
                attempts.append(e.get("name", ""))
                fwd = dict(payload, model=e["model"])
                sent, usage = False, None
                try:
                    for text, u in streamer(_chat_endpoint(e), e["api_key"], fwd):
                        if u:
                            usage = u
                        if not sent:
                            self.send_response(200)
                            self.send_header("Content-Type",
                                             "text/event-stream; charset=utf-8")
                            self.send_header("Cache-Control", "no-store")
                            self.end_headers()
                            sent = True
                        chunk = {"id": "chatcmpl-ftm", "object": "chat.completion.chunk",
                                 "model": e["model"],
                                 "choices": [{"index": 0,
                                              "delta": dict({"content": text},
                                                            **({"tool_calls": usage.pop("_tool_calls")} if isinstance(usage, dict) and usage.get("_tool_calls") else {})),
                                              "finish_reason": None}]}
                        self.wfile.write(
                            f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
                            .encode("utf-8"))
                        self.wfile.flush()
                except Exception as exc:
                    if sent:
                        # 已输出部分保留：补 [DONE] 收尾并记账，不换家重答
                        try:
                            self.wfile.write(b"data: [DONE]\n\n")
                        except (BrokenPipeError, ConnectionResetError):
                            pass
                        _record_usage_merged(
                            path, e, usage, via="route", attempts=attempts,
                            reason=_route_reason(e, difficulty=difficulty),
                            difficulty=difficulty)
                        return
                    failures.append(f"{e.get('name')}：{exc}")
                    _maybe_cooldown(data, e, None, exc)
                    continue
                if sent:
                    try:
                        self.wfile.write(b"data: [DONE]\n\n")
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    _record_usage_merged(
                        path, e, usage, via="route", attempts=attempts,
                        reason=_route_reason(e, difficulty=difficulty),
                        difficulty=difficulty)
                    return
                failures.append(f"{e.get('name')}：空回复")
            self._send_json({"error": {"message": "全部平台都调用失败："
                                        + "；".join(failures),
                                        "type": "all_providers_failed"}}, 502)

        def log_message(self, *args):
            pass  # 日志不打印请求内容与密钥

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


def cmd_route(port=8766, path=CONFIG, hard=False):
    if not 1 <= port <= 65535:
        print(f"端口不对：{port}，应在 1-65535 之间。")
        return 2
    data = load(path)
    if not str((data.get("router") or {}).get("token") or ""):
        def _gen(d):
            d.setdefault("router", {})["token"] = secrets.token_urlsafe(24)
        update_config(path, _gen)
        data = load(path)
        print("已自动生成本地令牌 router.token，客户端 api_key 填这个令牌。")
    if not route_candidates(data):
        print("没有能调用的平台：请在 config.json 里给至少一个平台填 api_key 和 model。")
        return 1
    try:
        server = make_route_server(port, path, hard=hard)
    except OSError as exc:
        print(f"路由器启动失败（端口 {port} 可能被占用）：{exc}")
        return 1
    print(f"AI 成本路由器在 http://127.0.0.1:{port}/v1 （只绑本机，Ctrl+C 退出）")
    print("工具里把 base_url 改成上面地址、model 写 auto 即可；"
          "按快过期>便宜选家，失败自动换家。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def saved_summary(data):
    """省钱汇总：只统计有 token 记录的调用，未知用量不编造金额。"""
    log = [r for r in (data.get("usage_log") or []) if isinstance(r, dict)]
    known = [r for r in log if isinstance(r.get("saved_estimate"), (int, float))]
    free_calls = sum(1 for r in known if not r.get("cost_estimate"))
    return {
        "calls": len(log),
        "known_calls": len(known),
        "total_tokens": sum(int(r["total_tokens"]) for r in log
                            if isinstance(r.get("total_tokens"), (int, float))),
        "saved": round(sum(r["saved_estimate"] for r in known), 6),
        "cost": round(sum(r.get("cost_estimate") or 0 for r in known), 6),
        "free_ratio": (free_calls / len(known)) if known else None,
        "route_log": [r for r in log if r.get("via") == "route"][-20:],
    }


def cmd_stats(path=CONFIG, week=False, today=None, saved=False):
    data = load(path)
    if saved:
        s = saved_summary(data)
        if not s["known_calls"]:
            print("暂无省钱数据：先用 ftm route 或 ftm ask 调用几次，"
                  "有 token 记录后这里会算估算省了多少。")
            return 0
        print(f"估算已省 ${s['saved']:.4f}（实际花费 ${s['cost']:.4f}，"
              f"共 {s['calls']} 次调用、{s['total_tokens']} token）")
        print(f"口径：省钱 = 若走付费参照价 ${reference_price(data)}/千 token "
              "本应花的钱 - 实际花的钱；免费额度记为全省。只是估算，"
              "参照价可在 config.json 的 router.reference_price_per_1k_tokens 改，各平台单价为内置估算、来源以官网为准，省钱为估算不当真账单，"
              "各家实际单价填 price_per_1k_tokens（不填按免费 0）。")
        if s["route_log"]:
            print("\n选家日志（最近 20 条）：")
            for r in s["route_log"]:
                attempts = r.get("attempts") or [r.get("platform", "")]
                chain = " → ".join(attempts)
                tokens = r.get("total_tokens")
                print(f"{r.get('time')} [{r.get('difficulty') or 'normal'}] "
                      f"{chain}（{r.get('reason') or ''}）"
                      f"token={tokens if tokens is not None else '未知'} "
                      f"估算省 ${r['saved_estimate']:.4f}"
                      if isinstance(r.get("saved_estimate"), (int, float)) else
                      f"{r.get('time')} {chain} token=未知")
        return 0
    log = [r for r in (data.get("usage_log") or []) if isinstance(r, dict)]
    if week:
        today = today or date.today()
        start = today - timedelta(days=6)
        def in_week(r):
            try:
                return start <= datetime.fromisoformat(
                    str(r.get("time"))).date() <= today
            except ValueError:
                return False
        log = [r for r in log if in_week(r)]
        print(f"最近 7 天用量小结（{start} ~ {today}）：")
    if not log:
        print("这段时间还没有用量记录。" if week else
              "还没有用量记录。用 ask 问过模型后这里会有统计。")
        return 0
    by = {}
    for r in log:
        if not isinstance(r, dict):
            continue
        b = by.setdefault(str(r.get("platform", "?")),
                          {"calls": 0, "total": 0, "unknown": 0})
        b["calls"] += 1
        total = r.get("total_tokens")
        if isinstance(total, (int, float)) and not isinstance(total, bool):
            b["total"] += int(total)
        else:
            b["unknown"] += 1
    print(f"{'平台':<24}{'调用次数':<10}{'总 token':<12}未知用量次数")
    print("-" * 60)
    for name, b in sorted(by.items(), key=lambda kv: -kv[1]["calls"]):
        print(f"{name:<24}{b['calls']:<10}{b['total']:<12}{b['unknown']}")
    last = log[-1] if log else {}
    print(f"\n最近一次：{last.get('time')} {last.get('platform')} "
          f"total_tokens={last.get('total_tokens') if last.get('total_tokens') is not None else '未知'}")
    return 0


def apply_web_update(data, form):
    """处理看板表单：按下标改额度/到期日。校验不过抛 ValueError，不写坏数据。"""
    idx = int(form.get("idx", [""])[0])
    rows = data["platforms"]
    if not 0 <= idx < len(rows):
        raise ValueError("条目不存在")
    quota_raw = form.get("quota", [""])[0].strip()
    expires_raw = form.get("expires", [""])[0].strip()
    quota = None if quota_raw == "" else parse_quota(quota_raw)
    parsed = parse_date(expires_raw) if expires_raw else None
    expires = parsed.isoformat() if parsed else None  # "-" 与留空都按未知存 null
    rows[idx]["quota"] = quota
    rows[idx]["expires"] = expires
    return rows[idx]


def render_html(data, today=None, message="", token=""):
    today = today or date.today()
    esc = lambda v: html.escape(str(v))
    # 顶部省钱卡：本月已省（估算），没数据显「暂无」不显 0
    log = [r for r in (data.get("usage_log") or []) if isinstance(r, dict)]
    month = today.strftime("%Y-%m")
    month_saved = [r["saved_estimate"] for r in log
                   if str(r.get("time", "")).startswith(month)
                   and isinstance(r.get("saved_estimate"), (int, float))]
    s = saved_summary(data)
    saved_big = f"${sum(month_saved):.2f}" if month_saved else "暂无"
    calls = str(s["calls"]) if s["calls"] else "暂无"
    free_ratio = (f"{s['free_ratio'] * 100:.0f}%"
                  if s["free_ratio"] is not None else "暂无")
    # 快过期额度：7 天内到期且有额度的，按单位分组不合计
    expiring = {}
    for e in data["platforms"]:
        left = days_left(e, today)
        if left is not None and 0 <= left <= 7 and isinstance(e.get("quota"), (int, float)):
            expiring[unit_of(e)] = expiring.get(unit_of(e), 0) + e["quota"]
    expiring_text = " · ".join(
        f"{fmt_amount(v)} {u}" if u != "未标注单位" else fmt_amount(v)
        for u, v in sorted(expiring.items())) or "暂无"
    # 各家一行：按到期排序，单位不同分组，额度条按组内最大值比例
    groups = {}
    for i, e in enumerate(data["platforms"]):
        label = CATEGORY_LABELS.get(e.get("category", "ai_token"), "其他")
        groups.setdefault(f"{label} · {unit_of(e)}", []).append(i)
    sections = []
    if not data["platforms"]:
        sections.append('<div class="card empty">还没有平台条目。先运行 '
                        '<code>ftm init</code> 生成模板，填上 api_key 和 model，'
                        '再回来刷新。</div>')
    for unit in sorted(groups, key=lambda u: ([CATEGORY_LABELS[c] for c in CATEGORIES].index(u.split(" · ")[0]) if u.split(" · ")[0] in CATEGORY_LABELS.values() else 99, u)):
        idxs = sorted(groups[unit],
                      key=lambda i: (days_left(data["platforms"][i], today) is None,
                                     days_left(data["platforms"][i], today) or 0))
        max_q = max([data["platforms"][i].get("quota") if isinstance(data["platforms"][i].get("quota"), (int, float)) else 0 for i in idxs] + [0])
        rows = []
        for i in idxs:
            e = data["platforms"][i]
            left = days_left(e, today)
            if left is None:
                dot = "gray"
            elif left < 0:
                dot = "red"
            elif left <= 3:
                dot = "orange"
            else:
                dot = "green"
            q = e.get("quota")
            q_num = q if isinstance(q, (int, float)) and not isinstance(q, bool) else None
            pct = int(100 * q_num / max_q) if q_num and max_q else 0
            quota_val = "" if q is None else html.escape(str(q), quote=True)
            quota_text = fmt_amount(q_num) if q_num is not None else "未填"
            expires_val = html.escape(str(e.get("expires") or ""), quote=True)
            rows.append(
                f'<div class="row{" warn" if dot == "orange" else ""}">'
                f'<span class="dot {dot}"></span>'
                f'<div class="grow"><div class="name">{esc(e.get("name", ""))}'
                f'<span class="status">{quota_text} · {esc(status(e, today))}</span></div>'
                f'<div class="bar"><i style="width:{pct}%"></i></div></div>'
                f'<form method="post">'
                f'<input type="hidden" name="token" value="{html.escape(token, quote=True)}">'
                f'<input type="hidden" name="idx" value="{i}">'
                f'<input name="quota" value="{quota_val}" size="9" placeholder="额度"> '
                f'<input name="expires" value="{expires_val}" size="10" placeholder="YYYY-MM-DD"> '
                f'<button type="submit">保存</button></form></div>')
        sections.append(f'<div class="card"><h2>{esc(unit)}</h2>'
                        + "".join(rows) + "</div>")
    # 选家日志：最近 20 条，失败换家标橙
    log_rows = []
    for r in reversed(s["route_log"]):
        attempts = r.get("attempts") or [r.get("platform", "")]
        failed = len(attempts) > 1
        chain = " → ".join(esc(a) for a in attempts)
        tokens = r.get("total_tokens")
        usage = f"{tokens} token" if tokens is not None else "用量未知"
        saved = (f"估算省 ${r['saved_estimate']:.4f}"
                 if isinstance(r.get("saved_estimate"), (int, float)) else "")
        log_rows.append(
            f'<div class="log{" failover" if failed else ""}">'
            f'<span class="time">{esc(str(r.get("time", ""))[5:16])}</span>'
            f'<span class="capsule">{esc(r.get("difficulty") or "normal")}</span>'
            f'<span class="grow">{chain}'
            f'<span class="reason">{esc(r.get("reason") or "")}</span></span>'
            f'<span class="usage">{usage} {saved}</span></div>')
    log_card = ('<div class="card"><h2>选家日志</h2>' + "".join(log_rows) + "</div>"
                if log_rows else
                '<div class="card"><h2>选家日志</h2><p class="empty">暂无路由记录。'
                '运行 <code>ftm route</code> 后，工具的请求会记在这里。</p></div>')
    msg = f'<p class="msg">{esc(message)}</p>' if message else ""
    return ("<!DOCTYPE html><html lang=zh><head><meta charset=utf-8>"
            "<meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>免费 token 管家 · 成本路由器</title><style>"
            ":root{--bg:#F6F8FA;--card:#fff;--text:#14232E;--sub:#7A8A96;--line:#E6EDF2}"
            "@media(prefers-color-scheme:dark){:root{--bg:#101820;--card:#182430;"
            "--text:#EDF3F8;--sub:#93A5B4;--line:#263646}}"
            "*{box-sizing:border-box}body{font-family:system-ui;margin:0;padding:20px;"
            "background:var(--bg);color:var(--text)}"
            ".wrap{max-width:860px;margin:0 auto;display:flex;flex-direction:column;gap:14px}"
            ".card{background:var(--card);border-radius:16px;padding:16px 20px;"
            "box-shadow:0 1px 4px rgba(20,35,46,.06)}"
            "h1{font-size:20px;margin:0}h2{font-size:15px;margin:0 0 10px}"
            ".saved{font-size:40px;font-weight:600;color:#1A9E6B;line-height:1.1}"
            ".note{color:var(--sub);font-size:12px;margin-top:4px}"
            ".cells{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}"
            ".cell .v{font-size:20px;font-weight:600}.cell .k{color:var(--sub);font-size:12px}"
            ".row{display:flex;align-items:center;gap:12px;padding:10px 0;"
            "border-top:1px solid var(--line)}.row:first-of-type{border-top:0}"
            ".grow{flex:1;min-width:0}.name{font-weight:600}"
            ".status{color:var(--sub);font-weight:400;font-size:12px;margin-left:8px}"
            ".dot{width:10px;height:10px;border-radius:50%;flex:none}"
            ".dot.green{background:#1A9E6B}.dot.orange{background:#F08C1E}"
            ".dot.red{background:#D64545}.dot.gray{background:#9AA7B1}"
            ".bar{height:6px;background:var(--line);border-radius:3px;margin-top:6px}"
            ".bar i{display:block;height:6px;border-radius:3px;background:#2F7FD0}"
            ".log{display:flex;align-items:center;gap:10px;padding:8px 0;"
            "border-top:1px solid var(--line);font-size:14px}"
            ".log:first-of-type{border-top:0}.log.failover{color:#C46A0A}"
            ".time{color:var(--sub);font-size:12px;flex:none}"
            ".capsule{border:1px solid var(--line);border-radius:999px;"
            "padding:1px 8px;font-size:12px;flex:none}"
            ".reason{color:var(--sub);font-size:12px;margin-left:8px}"
            ".usage{color:var(--sub);font-size:12px;flex:none}"
            ".empty{color:var(--sub)}.msg{color:#1A9E6B;margin:0}"
            "input{background:var(--bg);color:var(--text);border:1px solid var(--line);"
            "border-radius:8px;padding:4px 6px}"
            "button{background:var(--bg);color:var(--text);border:1px solid var(--line);"
            "border-radius:8px;padding:4px 10px;cursor:pointer}"
            "</style></head><body><div class=wrap>"
            "<h1>免费 token 管家 · AI 成本路由器</h1>" + msg +
            '<div class="card"><div class="note">本月已省（估算）</div>'
            f'<div class="saved">{saved_big}</div>'
            '<div class="note">估算口径：若走付费参照价本应花的钱 − 实际花的钱，'
            '免费额度记为全省；参照价可在 config.json 里改。</div></div>'
            '<div class="cells">'
            f'<div class="card cell"><div class="v">{calls}</div>'
            '<div class="k">调用次数</div></div>'
            f'<div class="card cell"><div class="v">{free_ratio}</div>'
            '<div class="k">免费占比</div></div>'
            f'<div class="card cell"><div class="v">{esc(expiring_text)}</div>'
            '<div class="k">快过期额度（7 天内）</div></div></div>'
            + "".join(sections) + log_card +
            '<p class="note">额度/到期日可直接改，保存写回 config.json；'
            '留空=未填/未知。看板只绑 127.0.0.1，用完关掉。</p>'
            "</div></body></html>")


def cmd_web(port=8765, path=CONFIG):
    if not 1 <= port <= 65535:
        print(f"端口不对：{port}，应在 1-65535 之间。")
        return 2
    # 每次启动生成随机 token 埋进表单：别的网站跨站 POST 到 127.0.0.1
    # 拿不到 token，改不了额度（CSRF 防护）；Host 校验挡 DNS rebinding。
    token = secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, body_text, code=200):
            body = body_text.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _host_ok(self):
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            return host in ("127.0.0.1", "localhost", "[::1]")

        def _origin_ok(self):
            origin = self.headers.get("Origin") or ""
            if not origin:
                return True
            host = urllib.parse.urlparse(origin).hostname or ""
            return host in ("127.0.0.1", "localhost", "::1")

        def do_GET(self):
            if not self._host_ok() or not self._origin_ok():
                self._send("forbidden", 403)
                return
            if urllib.parse.urlparse(self.path).path != "/":
                self._send("not found", 404)
                return
            try:
                self._send(render_html(load(path), token=token))
            except ConfigError as exc:
                self._send(html.escape(str(exc)), 500)

        def do_POST(self):
            if not self._host_ok() or not self._origin_ok():
                self._send("forbidden", 403)
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 <= length <= 65536:
                self._send("request too large", 413)
                return
            try:
                form = urllib.parse.parse_qs(
                    self.rfile.read(length).decode("utf-8"))
                if not secrets.compare_digest(form.get("token", [""])[0], token):
                    self._send("forbidden", 403)
                    return
                entry = update_config(
                    path, lambda data: dict(apply_web_update(data, form)))
                data = load(path)
                self._send(render_html(data, token=token,
                                       message=f"已保存 {entry.get('name','')}"))
            except (ValueError, KeyError, ConfigError) as exc:
                try:
                    page = render_html(load(path), token=token,
                                       message=f"保存失败：{exc}")
                except ConfigError:
                    page = html.escape(f"保存失败：{exc}")
                self._send(page, 400)

        def log_message(self, *args):
            pass

    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as exc:
        print(f"看板启动失败（端口 {port} 可能被占用）：{exc}")
        return 1
    server.daemon_threads = True
    print(f"看板在 http://127.0.0.1:{port} （只绑本机，Ctrl+C 退出）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("help", "-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] in ("--version", "-V", "version"):
        print(f"free-token-manager {VERSION}")
        return 0
    cmd, args = argv[0], argv[1:]
    try:
        if cmd == "init" and not args:
            return cmd_init()
        if cmd == "list" and not args:
            return cmd_list()
        if cmd == "templates" and not args:
            return cmd_templates()
        if cmd == "add-template" and len(args) in (2, 3):
            return cmd_add_template(*args)
        if cmd == "export-ics" and len(args) <= 1:
            return cmd_export_ics(*args)
        if cmd == "radar":
            cat = None
            if "--category" in args:
                i=args.index("--category"); cat=args[i+1] if i+1<len(args) else None
            return cmd_radar(category=cat)
        if cmd == "add":
            cat="ai_token"; rest=[]
            i=0
            while i<len(args):
                if args[i]=="--category" and i+1<len(args): cat=args[i+1]; i+=2
                else: rest.append(args[i]); i+=1
            if len(rest)==3:
                return cmd_add(*rest, category=cat)
        if cmd == "update" and len(args) in (2, 3):
            return cmd_update(args[0], args[1],
                              expires=args[2] if len(args) == 3 else None)
        if cmd == "remove" and len(args) == 1:
            return cmd_remove(*args)
        if cmd == "pick" and not args:
            return cmd_pick()
        if cmd == "remind":
            days = [a for a in args if not a.startswith("--")]
            flags = {a for a in args if a.startswith("--")}
            if len(days) <= 1 and flags <= {"--quiet", "--webhook"}:
                try:
                    within = int(days[0]) if days else 3
                except ValueError:
                    print(f"参数不对：天数应该是整数，收到 {days[0]!r}")
                    return 2
                return cmd_remind(within=within,
                                  quiet="--quiet" in flags,
                                  webhook="--webhook" in flags)
        if cmd == "sync" and not args:
            return cmd_sync()
        if cmd == "ask" and args:
            flags = {a for a in args if a in ("--hard", "--easy", "--no-stream")}
            words = [a for a in args if a not in flags]
            if words:
                return cmd_ask(" ".join(words),
                               stream="--no-stream" not in flags,
                               difficulty=("hard" if "--hard" in flags else
                                           "easy" if "--easy" in flags else None))
        if cmd == "chat" and set(args) <= {"--no-stream"}:
            return cmd_chat(stream="--no-stream" not in args)
        if cmd == "stats" and set(args) <= {"--week", "--saved"}:
            return cmd_stats(week="--week" in args, saved="--saved" in args)
        if cmd == "route":
            if args and args[0] in ("-h", "--help"):
                print(__doc__)
                return 0
            ports = [a for a in args if not a.startswith("--")]
            if len(ports) <= 1 and set(args) - set(ports) <= {"--hard"}:
                try:
                    port = int(ports[0]) if ports else 8766
                except ValueError:
                    print(f"参数不对：端口应该是整数，收到 {ports[0]!r}")
                    return 2
                return cmd_route(port=port, hard="--hard" in args)
        if cmd == "web" and len(args) <= 1:
            try:
                port = int(args[0]) if args else 8765
            except ValueError:
                print(f"参数不对：端口应该是整数，收到 {args[0]!r}")
                return 2
            return cmd_web(port=port)
    except ConfigError as exc:
        print(str(exc))
        return 2
    except ValueError as exc:
        print(f"参数不对：{exc}")
        return 2
    except BrokenPipeError:
        return 0
    print("没看懂这个命令：" + " ".join(argv) + "\n")
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
