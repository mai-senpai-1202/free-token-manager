# free-token-manager · 免费 token 管家

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg)

**Stop letting free AI credits expire. Use the expiring ones first.**

各家 AI 平台都在送免费额度，魔搭、百炼、硅基流动、OpenRouter、Groq、Gemini……
送的量不小，但散在十几个网站，过期时间各不一样。
额度过期作废了你都不知道，真要用的时候又去花钱买。

别人省 token 靠少说话。**这个工具直接让你不花钱：先把免费的用完。**

## 快速开始

零第三方依赖，只要 Python 3.8+。一行命令安装（装到 ~/.local/bin，之后直接敲 ftm）：

```bash
curl -fsSL https://raw.githubusercontent.com/mai-senpai-1202/free-token-manager/main/install.sh | sh
ftm init                   # 生成配置 ~/.config/free-token-manager/config.json
# 把各平台的 api_key 填进 config.json（只存本地）
ftm sync                   # 自动查余额（有公开接口的平台）
ftm list                   # 看板（按单位分组）
ftm web                    # 本地网页看板 http://127.0.0.1:8765
ftm ask "你好"              # 用先过期的平台问模型，失败自动换下一家（需填 model）
ftm chat                   # 连续对话，失败换家不丢上下文，/exit 退出
ftm stats                  # 用量统计
ftm pick                   # 下一个用哪个平台
ftm remind                 # 3 天内过期提醒（remind 7 改成 7 天）
```

也可以克隆仓库直接跑 `python3 ftm.py ...`，用法一样。

## 长什么样

```text
$ python3 ftm.py list
平台                      剩余额度          到期            状态
------------------------------------------------------------------------
示例平台甲                   240.0万        2026-12-28    ⚠ 3 天后过期
示例平台乙                   100.0万        2027-03-21    86 天后过期
ModelScope 魔搭           未填            -             到期日未知
...

$ python3 ftm.py pick
下一个用：示例平台甲（剩 240.0万，⚠ 3 天后过期）

$ python3 ftm.py remind
⚠ 示例平台甲 剩 240.0万，3 天后过期（2026-12-28），赶紧用掉。
```

（示例为假数据。）

## 功能

- **自动查余额** `sync`：OpenRouter、DeepSeek、硅基流动、月之暗面、阶跃星辰、Novita AI 有公开查余额接口，填了 api_key 就自动同步剩余额度；没有接口的平台如实跳过，不编造数字
- **直接调用模型** `ask "问题"`：按先过期顺序挑可用平台（填了 api_key 和 model 的），走 OpenAI 兼容接口直接回答；一家失败自动换下一家，全部失败才报错并说明每家原因
- **连续对话** `chat`：多轮上下文聊天，按先过期顺序用额度，一家失败自动换下一家且上下文不丢，`/exit` 退出
- **用量统计** `stats`：每次 ask/chat 记录平台、时间和 token 用量（接口没返回 usage 就记未知，不编造），汇总看额度花在哪
- **网页看板** `web`：本地网页版看板，只绑 127.0.0.1；额度/到期日可直接在页面上改，保存写回 config.json
- **额度看板** `list`：按单位分组（USD / CNY / 未标注），同单位才合计，不同单位不强行换算；快过期的排前面并警告
- **先用快过期的** `pick`：自动推荐下一个该用哪个平台，不让免费额度烂在手里；已过期、没额度的自动跳过
- **过期提醒** `remind [天数] [--quiet] [--webhook]`：输出 N 天内要过期的额度（默认 3 天）；`--quiet` 没提醒时不输出，适合定时任务；`--webhook` 把提醒发到 config.json 里自填的 `webhook_url`（默认空=不发，填了才发）
- **维护条目** `add` / `update`：加平台、改剩余额度，一行命令
- **平台模板** `init`：预置魔搭、百炼、硅基流动、OpenRouter、Groq、Gemini、DeepSeek、Cerebras、Cloudflare Workers AI、月之暗面、智谱 GLM、阶跃星辰、Novita AI，额度留空，填 api_key 后可自动同步

## 隐私

- 默认不联网；只有你主动跑 `sync` / `ask` / `chat` 时，才会带着对应平台的密钥去请求该平台本身；`remind --webhook` 只把提醒文本发到你自己填的 webhook 地址
- `config.json` 只存在你自己电脑上；密钥只发给它所属的平台，绝不发给第三方
- 网页看板只绑 127.0.0.1，外网访问不到
- `config.json` 已写进 `.gitignore`，不会被误提交

## 说明

各平台免费额度的具体数字和规则以官网为准，本项目不编造赠送数字，模板里额度一律留空。
有查余额接口的平台用 `sync` 自动同步；没有接口的平台靠手动维护（`update` 一行命令）。

## 路线图

- [ ] 按任务难度选模型：日常走免费小模型，难题才切强的
- [x] 能查额度的平台自动同步（sync）
- [x] 直接调用模型（ask，先用快过期的）
- [x] 本地网页看板（web）
- [x] 一键安装（install.sh）、连续对话（chat）、过期 webhook 提醒
- [ ] 每周用量小结

## 参与

发现哪个平台有免费额度没收录、哪个用法不对，欢迎提 Issue。
不要在 Issue 里贴你的密钥和账号信息。

## 许可证

MIT，见 [LICENSE](LICENSE)。
