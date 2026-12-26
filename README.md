# free-token-manager · 免费 token 管家

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg)

**Stop letting free AI credits expire. Use the expiring ones first.**

各家 AI 平台都在送免费额度，魔搭、百炼、硅基流动、OpenRouter、Groq、Gemini……
送的量不小，但散在十几个网站，过期时间各不一样。
额度过期作废了你都不知道，真要用的时候又去花钱买。

别人省 token 靠少说话。**这个工具直接让你不花钱：先把免费的用完。**

## 快速开始

零第三方依赖，只要 Python 3.8+：

```bash
git clone https://github.com/mai-senpai-1202/free-token-manager.git
cd free-token-manager
python3 ftm.py init        # 生成带常见平台模板的 config.json
# 把各平台剩余额度和到期日填进 config.json
python3 ftm.py list        # 看板
python3 ftm.py pick        # 下一个用哪个平台
python3 ftm.py remind      # 3 天内过期提醒（remind 7 改成 7 天）
```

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

- **额度看板** `list`：每个平台剩多少、哪天过期，快过期的排最前面并警告
- **先用快过期的** `pick`：自动推荐下一个该用哪个平台，不让免费额度烂在手里；已过期、没额度的自动跳过
- **过期提醒** `remind [天数]`：输出 N 天内要过期的额度（默认 3 天），放进定时任务每天跑一遍
- **维护条目** `add` / `update`：加平台、改剩余额度，一行命令
- **平台模板** `init`：预置魔搭、百炼、硅基流动、OpenRouter、Groq、Gemini、DeepSeek、Cerebras、Cloudflare Workers AI，额度留空你自己填

## 隐私

- 纯本地运行，**不联网、不上传任何数据**
- `config.json` 只存在你自己电脑上；密钥字段可选填，填了也只存本地，本工具绝不外发
- `config.json` 已写进 `.gitignore`，不会被误提交

## 说明

各平台免费额度的具体数字和规则以官网为准，本项目不编造赠送数字，模板里额度一律留空。
额度靠你手动维护（`update` 一行命令），因为多数平台不提供查额度的接口。

## 路线图

- [ ] 按任务难度选模型：日常走免费小模型，难题才切强的
- [ ] 能查额度的平台自动同步
- [ ] 每周用量小结

## 参与

发现哪个平台有免费额度没收录、哪个用法不对，欢迎提 Issue。
不要在 Issue 里贴你的密钥和账号信息。

## 许可证

MIT，见 [LICENSE](LICENSE)。
