# free-token-manager · 免费 token 管家 + AI 成本路由器

中文说明 · [English](README.en.md)

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg)

**别让免费额度过期。每个请求自动走快过期、最便宜的那家，失败自动换家。**

Stop letting free AI credits expire — route every request to the credit that expires first.

各家 AI 平台都在送免费额度，魔搭、百炼、硅基流动、OpenRouter、Groq、Gemini……
送的量不小，但散在十几个网站，过期时间各不一样。
额度过期作废了你都不知道，真要用的时候又去花钱买。

别人省 token 靠少说话。**这个工具直接让你不花钱：先把免费的用完。**

## 成本路由器：三行命令

```bash
ftm route        # 启动本地代理 http://127.0.0.1:8766/v1（只绑本机）
curl http://127.0.0.1:8766/v1/chat/completions -d '{"model":"auto","messages":[{"role":"user","content":"你好"}]}'
ftm stats --saved   # 看估算省了多少钱、每次选了哪家
```

任何支持 OpenAI 接口的工具，把 `base_url` 改成 `http://127.0.0.1:8766/v1`、`model` 写 `auto` 就行。
路由器自己挑：**快过期的免费额度先用，同到期便宜的先用，难题强模型优先（`ftm route --hard`）**；
一家报错、限流或额度空，自动换下一家并冷却它，流式输出也透传（已出字中途断掉保留已输出、不重答）。
`GET /v1/models` 能看到 `auto` 和已配置的模型；首次运行自动生成本地令牌 `router.token`，客户端 `api_key` 填这个令牌。

省钱看板（`ftm web`，**示例为假数据**）：

```text
本月已省（估算）  $12.40        调用次数 128 · 免费占比 92% · 快过期额度 9.5 USD
选家日志  12-27 10:42 [easy] 示例平台甲（快过期先用）2000 token 估算省 $0.0040
```

省钱口径写明是估算：省钱 = 若走付费参照价本应花的钱 − 实际花的钱，免费额度记为全省。
参照价默认 $0.002/千 token，可在 config.json 的 `router.reference_price_per_1k_tokens` 改；
各家实际单价填条目的 `price_per_1k_tokens`（不填按免费 0）；单价为内置估算、来源以官网为准，省钱为估算不当真账单。用量未知时不编造金额。

## 隐私先说清

默认不联网；密钥只发给它所属的平台、只走 https，重定向到别的域名时自动摘掉密钥；示例全是假数据，没有真实凭据。路由器和看板都只绑 127.0.0.1，日志不打印密钥与请求正文。细节见下方「隐私」。

## 快速开始

零第三方依赖，只要 Python 3.8+。推荐克隆后先看脚本再运行（装到 ~/.local/bin，之后直接敲 ftm）：

```bash
git clone https://github.com/mai-senpai-1202/free-token-manager.git
cd free-token-manager
# 先看 install.sh 内容确认无误，再运行；或直接 python3 ftm.py
sh install.sh
ftm init                   # 生成配置 ~/.config/free-token-manager/config.json
# 把各平台的 api_key 填进 config.json（只存本地）
ftm list                   # 看板（按单位分组）
```

<details>
<summary>更多命令（点开看）</summary>

```bash
ftm sync                   # 自动查余额（有公开接口的平台）
ftm web                    # 本地网页看板 http://127.0.0.1:8765
ftm ask "你好"              # 流式回答；按难度选平台，失败自动换下一家（需填 model）
ftm ask --hard "难题"       # 难题优先强模型（tier 3）；--easy 优先便宜/快过期；--no-stream 关流式
ftm chat                   # 连续对话（流式），上下文自动截断，失败换家不丢，/exit 退出
ftm route                  # AI 成本路由器代理 http://127.0.0.1:8766/v1（--hard 强模型优先）
ftm stats --saved          # 省钱估算与选家日志
ftm stats --week           # 最近 7 天用量小结（stats 看全部）
ftm pick                   # 下一个用哪个平台
ftm remind                 # 3 天内过期提醒（remind 7 改成 7 天）
ftm add 名称 额度 到期日    # 手动加平台（到期日 YYYY-MM-DD，- 表示未知）
ftm update 名称 额度        # 改剩余额度（可再带一个到期日）
ftm remove 名称            # 删条目
```

</details>

也可以一行命令安装：`curl -fsSL https://raw.githubusercontent.com/mai-senpai-1202/free-token-manager/main/install.sh | sh`。注意管道执行无法先审脚本，介意者用上面的克隆方式。

Windows 没有 sh，一键安装脚本用不了：克隆后在仓库目录运行 `py ftm.py list`（或 `python ftm.py list`）；配置在 `%USERPROFILE%\.config\free-token-manager\config.json`。

也可以克隆仓库直接跑 `python3 ftm.py ...`，用法一样。

## 长什么样

```text
$ ftm list

【USD】共 1 个平台，已填额度合计 9.5 USD
平台                      剩余额度              到期            状态
----------------------------------------------------------------------------
OpenRouter                9.5 USD             2027-06-30    正常

【未标注单位】共 2 个平台（额度单位不明，不合计）
平台                      剩余额度              到期            状态
----------------------------------------------------------------------------
示例平台甲                 240万               2027-06-30    正常
ModelScope 魔搭           未填                -             到期日未知

$ ftm pick
下一个用：示例平台甲（剩 240万，2027-06-30 到期）

$ ftm remind
示例平台甲 剩 240万，2027-06-30 到期，暂无临期提醒。
```

**（示例为假数据，日期与额度均为演示。）**

## 全品类免费额度雷达

不止 AI token：云服务器/算力、存储、域名/证书、订阅会员、API 额度的免费档和到期日一起管，七个品类一张账本。

```bash
ftm radar                          # 按紧急度排序：已过期 > 3天 > 7天 > 30天
ftm radar --category cloud         # 只看某一品类
ftm templates                      # 预置免费档模板（16 个）
ftm add-template iCloud 2027-01-10 5   # 按模板一键添加，只填到期日和剩余额度
ftm add 我的服务器 1 2027-06-21 --category cloud
ftm export-ics                     # 导出日历，到期前 30/7/3/1 天提醒，导入手机日历
```

- 模板覆盖魔搭、百炼、OpenRouter、Groq、Gemini；AWS、Azure、Oracle Cloud、Cloudflare、GitHub Codespaces、Actions 分钟；Google Drive、iCloud；高德、和风天气；通用订阅会员。模板不预填额度数字，以各官网为准
- 旧 config.json 自动迁移：原条目默认归 AI token 品类，数据不丢；非 AI 品类不存密钥
- 网页看板按品类分组显示

## 功能

- **AI 成本路由器** `route`：本地 OpenAI 兼容代理（127.0.0.1:8766/v1），工具改 base_url、model 写 auto 即可；快过期免费优先、同到期便宜优先、难题强模型优先（策略可在 config.json 的 `router.strategy` 配 expiry/cheap/strong），失败自动换家（同一提示词会发给下一家）、限流冷却、流式透传；每次调用记平台/模型/token/估算省钱，`stats --saved` 与网页看板看省钱统计和选家日志
- **自动查余额** `sync`：OpenRouter、DeepSeek、硅基流动、月之暗面、阶跃星辰、Novita AI 有公开查余额接口，填了 api_key 就自动同步剩余额度；没有接口的平台如实跳过，不编造数字
- **直接调用模型** `ask "问题"`：流式输出，走 OpenAI 兼容接口；简单问题优先便宜/小模型（tier 低）和快过期的额度，难题优先强模型（tier 高），`--hard`/`--easy` 可手动指定，`--no-stream` 关流式；没出字就失败自动换下一家，流式中途断掉保留已输出部分不重答
- **连续对话** `chat`：流式多轮聊天，按难度选平台，失败换家上下文不丢，上下文太长自动截断最旧问答，`/clear` 清空、`/exit` 退出
- **用量统计** `stats [--week]`：每次 ask/chat 记录平台、时间和 token 用量（接口没返回 usage 就记未知，不编造）；`--week` 只看最近 7 天小结
- **网页看板** `web`：本地网页版看板，只绑 127.0.0.1；额度/到期日可直接在页面上改，保存写回 config.json；文件锁保证看板与命令行同时改不互相覆盖。注意：外网进不来，但同机其他用户或恶意本地程序仍可能访问本机端口，用完关掉，不要长期挂着
- **额度看板** `list`：按单位分组（USD / CNY / 未标注），同单位才合计，不同单位不强行换算；快过期的排前面并警告
- **先用快过期的** `pick`：自动推荐下一个该用哪个平台，不让免费额度烂在手里；已过期、没额度的自动跳过
- **过期提醒** `remind [天数] [--quiet] [--webhook]`：输出 N 天内要过期的额度（默认 3 天）；`--quiet` 没提醒时不输出，适合定时任务；`--webhook` 把提醒发到 config.json 里自填的 `webhook_url`（默认空=不发，填了才发）。注意：webhook 会把平台名、剩余额度、到期日发到你填的地址，只填你自己控制的私有频道，不要填公开群/公开频道
- **维护条目** `add` / `update` / `remove`：加平台、改剩余额度（可顺带改到期日）、删条目，一行命令；`add --category` 指定品类
- **平台模板** `init`：预置魔搭、百炼、硅基流动、OpenRouter、Groq、Gemini、DeepSeek、Cerebras、Cloudflare Workers AI、月之暗面、智谱 GLM、阶跃星辰、Novita AI、Cohere，额度留空，填 api_key 后可自动同步

## 配置文件字段

`ftm init` 生成的 config.json 里，每个平台一条：

| 字段 | 填什么 |
|---|---|
| `name` | 平台名（认平台靠名字关键词，如 OpenRouter、硅基流动） |
| `quota` | 剩余额度数字；`null` 表示未填（按速率限流、没余额数字的平台填 null 也能 ask） |
| `expires` | 到期日 `YYYY-MM-DD`；`null` 表示未知 |
| `api_key` | 该平台的密钥，只存本地；`sync`/`ask`/`chat` 要用 |
| `model` | 模型名；`ask`/`chat` 要用 |
| `tier` | 模型强弱 1（便宜/小模型）/ 2（标准）/ 3（强模型），按难度选平台靠它 |
| `unit` | 可选，额度单位（如 USD / CNY / token），不填按已知平台推断 |
| `base_url` | 可选，OpenAI 兼容接口地址；已知平台不用填，Cloudflare 这类带账号 ID 的要自己填 |
| `provider` | 可选，名字认不出来时手动指定平台（如 `openrouter`） |
| `price_per_1k_tokens` | 可选，该家实际单价（USD/千 token）；不填按免费 0，省钱估算靠它 |
| `note` | 可选，备注 |

顶层还有 `webhook_url`（`remind --webhook` 的通知地址，默认空=不发）和 `router`（成本路由器配置）：
`reference_price_per_1k_tokens` 付费参照价（默认 0.002）、`strategy` 选家策略（expiry/cheap/strong）、
`token` 可选本地令牌（配了客户端请求须带 `Authorization: Bearer <token>`）、`cooldown_seconds` 限流冷却秒数（默认 60）。

## 隐私

- 默认不联网；只有你主动跑 `sync` / `ask` / `chat` / `route` 时，才会带着对应平台的密钥去请求该平台本身；`remind --webhook` 只把提醒文本发到你自己填的 webhook 地址
- `config.json` 只存在你自己电脑上；密钥只发给它所属的平台，绝不发给第三方
- 网页看板只绑 127.0.0.1，外网访问不到；表单带随机 token，别的网站跨站提交改不了你的额度
- 密钥只走 https（本机调试除外），拒绝明文 http 把密钥裸发出去；重定向到别的域名时自动摘掉密钥
- `config.json` 保存时权限收紧为 0600（只有你自己能读），且已写进 `.gitignore`，不会被误提交。注意：config.json 里的 api_key 是明文存储（未加密），0600 只防同机其他用户读取；整机备份、网盘同步、把配置发给别人都会带走密钥，不要把 config.json 放进同步目录或公开仓库

## 说明

各平台免费额度的具体数字和规则以官网为准，本项目不编造赠送数字，模板里额度一律留空。模板备注带规则核查日期（格式「规则核查：YYYY-MM-DD，以官网为准」）。2026-12-26 核查：Cerebras 现为需绑支付方式的一次性试用、非长期免费层，DeepSeek 官方未公布新人赠额，模板备注里已标明。2026-12-31 核查：Cohere Trial key 免费但限量、仅供测试不可用于生产/商业，模板备注里已标明。
有查余额接口的平台用 `sync` 自动同步；没有接口的平台靠手动维护（`update` 一行命令）。

## 路线图（已完成打勾）

- [x] 按任务难度选模型：tier 字段 + 简单优先便宜/快过期、难题优先强模型（--hard/--easy 可覆盖）
- [x] 能查额度的平台自动同步（sync）
- [x] 直接调用模型（ask，先用快过期的）
- [x] 本地网页看板（web）
- [x] 一键安装（install.sh）、连续对话（chat）、过期 webhook 提醒
- [x] 每周用量小结（stats --week）
- [x] AI 成本路由器（route 本地代理选家换家 + 省钱估算与选家日志）
- [x] 全品类免费额度雷达（七品类账本 + 16 模板 + ICS 到期提醒）

## 参与

发现哪个平台有免费额度没收录、哪个用法不对，欢迎提 Issue。
不要在 Issue 里贴你的密钥和账号信息。

## 许可证

MIT，见 [LICENSE](LICENSE)。
