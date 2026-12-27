# free-token-manager

中文说明 · English

**Stop letting free AI credits expire. Use the expiring ones first.**

Every AI platform hands out free credits — ModelScope, Alibaba Bailian, SiliconFlow, OpenRouter, Groq, Gemini… The amounts are real, but they are scattered across a dozen sites with different expiry dates. Credits expire unused, and you end up paying anyway.

Other tools save tokens by saying less. **This one saves money by spending the free credits first.**

## Quick start

Zero third-party dependencies, Python 3.8+ only.

```bash
git clone https://github.com/mai-senpai-1202/free-token-manager.git
cd free-token-manager
# Read install.sh first, then run it — or just use python3 ftm.py
sh install.sh

ftm init                   # create ~/.config/free-token-manager/config.json
# fill in each platform's api_key in config.json (stored locally only)
ftm sync                   # auto-check balances (platforms with a public API)
ftm list                   # dashboard (grouped by unit)
ftm route                  # start the local cost router (see below)
ftm web                    # local web dashboard http://127.0.0.1:8765
ftm ask "hello"            # streaming answer; picks by difficulty, fails over
ftm chat                   # multi-turn chat, /exit to quit
ftm stats --week           # usage summary for the last 7 days
ftm pick                   # which platform to use next
ftm remind                 # credits expiring within 3 days
```

On Windows there is no `sh`: clone the repo and run `py ftm.py list` (or `python ftm.py ...`). Config lives at `%USERPROFILE%\.config\free-token-manager\config.json`.

## AI cost router (`ftm route`)

Point any OpenAI-compatible client at the local router and it picks the platform for you — no code changes beyond `base_url`:

```bash
ftm route                  # local OpenAI-compatible proxy on 127.0.0.1
# set base_url to http://127.0.0.1:8766/v1 and api_key to the generated router.token
```

- **Selection**: soonest-to-expire credits first; ties go to the cheaper model. Hard-question mode prefers strong models (high `tier`).
- **Failover**: if a platform fails before producing output, the next one is tried automatically. If a stream dies mid-answer, partial output is kept instead of re-answering. Note: on failure the same prompt is sent to the next platform. Rate-limited or empty platforms are skipped and cooled down.
- **Accounting**: every call records platform, model, time and token usage (unknown when the API returns no usage — never faked). `sync` reconciles against real balances.
- **Savings dashboard**: estimated savings = what the same tokens would have cost on your default paid model − what you actually paid. The estimate and its unit prices are shown and editable; per-platform prices are built-in estimates (check provider sites); it is an estimate, not a bill.

(Example numbers in screenshots are fake data.)

## Features

- **Auto balance check** `sync`: platforms with a public balance API sync automatically; others are skipped honestly, no invented numbers.
- **Ask / chat** `ask`, `chat`: streaming, difficulty-based routing, failover without losing context.
- **Usage stats** `stats [--week]`: per-platform, per-week summaries.
- **Web dashboard** `web`: local only (127.0.0.1), edit quota/expiry in the page.
- **Expiry reminders** `remind [--webhook]`: cron-friendly; webhook only to a URL you configure — use a private channel, never a public one.

## Privacy

- Offline by default. Only `sync` / `ask` / `chat` / `route` contact the platform itself, with that platform's own key.
- Keys are stored **in plaintext** in local `config.json` (0600, gitignored). Backups and cloud-sync folders will carry them — keep the config out of synced directories and public repos.
- Keys travel over https only (localhost excepted); cross-domain redirects strip the Authorization header.
- The web dashboard and router bind 127.0.0.1 only. Other local users or malware on the same machine may still reach local ports — close them when done.
- Router logs never print keys.

## Notes

Free-credit rules change often; each provider's own site is authoritative. Template quotas are left blank and notes carry a check date.

## License

MIT.
