# free-token-manager

[中文说明](README.md) · English

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg)

**Stop letting free AI credits expire. Use the expiring ones first.**

Every AI platform hands out free credits — ModelScope, Alibaba Bailian,
SiliconFlow, OpenRouter, Groq, Gemini… The amounts are real, but they are
scattered across a dozen sites with different expiry dates. Credits expire
unused, and you end up paying anyway.

Other tools save tokens by saying less. **This one saves money by spending
the free credits first.**

## Quick start

Zero third-party dependencies, Python 3.8+ only. One-line install
(into `~/.local/bin`, then just type `ftm`):

```bash
curl -fsSL https://raw.githubusercontent.com/mai-senpai-1202/free-token-manager/main/install.sh | sh
ftm init                   # create ~/.config/free-token-manager/config.json
# fill in each platform's api_key in config.json (stored locally only)
ftm sync                   # auto-check balances (platforms with a public API)
ftm list                   # dashboard (grouped by unit)
ftm web                    # local web dashboard http://127.0.0.1:8765
ftm ask "hello"            # streaming answer; picks by difficulty, fails over
ftm ask --hard "prove it"  # hard question -> strongest model (tier 3) first
ftm chat                   # multi-turn chat, context auto-trimmed, /exit to quit
ftm stats --week           # usage summary for the last 7 days
ftm pick                   # which platform to use next
ftm remind                 # credits expiring within 3 days (remind 7 for 7)
ftm add NAME QUOTA DATE    # add a platform (DATE = YYYY-MM-DD, - = unknown)
ftm update NAME QUOTA      # update remaining quota (optional DATE too)
ftm remove NAME            # delete an entry
```

On Windows there is no `sh`, so clone the repo and run `python ftm.py ...`
instead — same commands. Cloning and running `python3 ftm.py ...` works
everywhere too.

## Features

- **Auto balance check** `sync`: OpenRouter, DeepSeek, SiliconFlow, Moonshot,
  StepFun and Novita AI expose a public balance API — fill in `api_key` and
  the remaining quota syncs automatically. Platforms without an API are
  skipped honestly; no numbers are ever invented.
- **Ask models directly** `ask "question"`: streaming output over
  OpenAI-compatible endpoints. Easy questions go to cheap/small models
  (low `tier`) and soon-to-expire credits first; hard questions go to strong
  models (high `tier`) first. Override with `--hard` / `--easy`, disable
  streaming with `--no-stream`. If a platform fails before producing output,
  the next one is tried automatically; if a stream dies mid-answer, the
  partial output is kept instead of re-answering.
- **Multi-turn chat** `chat`: streaming, failover without losing context,
  and the context is auto-trimmed (oldest turns dropped) so long chats do
  not burn tokens forever. `/clear` resets, `/exit` quits.
- **Usage stats** `stats [--week]`: every ask/chat records platform, time
  and token usage (unknown when the API returns no usage — never faked).
  `--week` shows only the last 7 days.
- **Web dashboard** `web`: local page bound to 127.0.0.1 only; edit
  quota/expiry in the page, saved back to config.json. File locking keeps
  the dashboard and CLI from overwriting each other's changes.
- **Quota dashboard** `list`: grouped by unit (USD / CNY / unlabeled);
  totals only within the same unit, no invented exchange rates.
  Soon-to-expire entries come first with warnings.
- **Use expiring credits first** `pick`: recommends the next platform;
  expired and empty entries are skipped.
- **Expiry reminders** `remind [days] [--quiet] [--webhook]`: `--quiet`
  prints nothing when there is nothing to remind (cron-friendly);
  `--webhook` posts the reminder to your own `webhook_url` in config.json
  (empty by default = never sends).
- **Platform templates** `init`: ModelScope, Bailian, SiliconFlow,
  OpenRouter, Groq, Gemini, DeepSeek, Cerebras, Cloudflare Workers AI,
  Moonshot, Zhipu GLM, StepFun, Novita AI. Quotas are left blank — fill in
  your own. Template notes flag policy changes found on 2026-12-26
  (e.g. Cerebras is now a payment-method trial, not a permanent free tier).

## Config fields

Each platform entry in config.json:

| Field | Meaning |
|---|---|
| `name` | Platform name (matched by keyword, e.g. OpenRouter, SiliconFlow) |
| `quota` | Remaining quota; `null` = unknown (rate-limited platforms can still `ask`) |
| `expires` | Expiry date `YYYY-MM-DD`; `null` = unknown |
| `api_key` | Your key for that platform, local only; used by `sync`/`ask`/`chat` |
| `model` | Model name; used by `ask`/`chat` |
| `tier` | Model strength 1 (cheap/small) / 2 (standard) / 3 (strong); drives difficulty routing |
| `unit` | Optional quota unit (USD / CNY / token); inferred when omitted |
| `base_url` | Optional OpenAI-compatible endpoint; needed for Cloudflare-style account URLs |
| `provider` | Optional explicit provider key when the name does not match |
| `note` | Optional remark |

Top-level `webhook_url` is the `remind --webhook` target (empty = off).

## Privacy

- Offline by default. Only `sync` / `ask` / `chat` contact the platform
  itself, with that platform's own key; `remind --webhook` sends only the
  reminder text to the URL you configured.
- `config.json` stays on your machine; keys are never sent to third parties.
- The web dashboard binds 127.0.0.1 only and its forms carry a random
  token, so other websites cannot change your quotas cross-site.
- Keys travel over https only (localhost excepted); cross-domain redirects
  strip the Authorization header.
- `config.json` is saved with 0600 permissions and is gitignored.

## Notes

Free-credit amounts and rules change often; the provider's own site and
console are authoritative. This project never invents grant numbers —
template quotas are blank. Platforms with a balance API sync via `sync`;
the rest are maintained manually (`update` is one command).

## Roadmap

- [x] Difficulty-based model routing (tier + --hard/--easy)
- [x] Auto-sync balances where an API exists (sync)
- [x] Direct model calls with streaming (ask/chat, expiring credits first)
- [x] Local web dashboard (web)
- [x] One-line install, expiry webhook reminders
- [x] Weekly usage summary (stats --week)

## Contributing

Found a platform with free credits that is not listed, or something wrong?
Issues welcome. Never paste your keys or account details in an issue.

## License

MIT, see [LICENSE](LICENSE).
