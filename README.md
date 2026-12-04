# wagent

Your own assistant on WhatsApp. Record expenses, set reminders, keep your schedule and find your
files by chatting with a WhatsApp number you control. It runs on your server and uses the LLM
you choose. It only answers the numbers you allow.

![wagent dashboard](docs/demo.gif)

**[Try the demo](https://wagent.faqihhakim.tech/app/?demo)** (made-up data, runs in your browser) ·
**[Website](https://wagent.faqihhakim.tech)**

```sh
curl -fsSL https://wagent.faqihhakim.tech/install.sh | sh
```

## What it does

| You send | wagent does |
|---|---|
| `makan siang 35rb` | records an expense of Rp35.000 in *makan* and repeats the values back |
| `total pengeluaran bulan ini?` | sums it in SQL, per category if you ask |
| `budget makan 1,5jt` · `sisa budget?` | monthly budgets with warnings |
| `besok jam 10 rapat sama Budi, ingetin sejam sebelumnya` | adds the event and a reminder at 09:00 |
| `ingetin minum obat tiap jam 8 malam` | repeating reminder (daily, weekly, monthly) |
| a PDF or photo | stores it. Search the text inside, or `/convert pdf`, `/convert docx` |
| `kirimin slip gaji bulan lalu` | finds the file *about* last month (not uploaded last month) and sends it |
| a voice note | transcribes it and handles it like typed text |
| a receipt photo captioned `struk` | drafts the expense. You confirm with *ya* |
| `hapus transaksi bakso` | asks first, and only deletes after you reply *ya* to that message |

Every morning it can also send you the day's agenda, reminders and this month's spending.

### Built to be trusted with your data

- **Numbers come from the database, never from the model.** Amounts are whole rupiah (`bigint`).
  Totals are computed in SQL and formatted by code. The model is told to repeat only numbers that
  a tool returned, and the morning summary is written entirely by code.
- **Nothing destructive happens without your yes.** Deleting or changing data only creates a
  pending action and a confirmation message. Code runs it after you reply *ya* to that message
  within 60 seconds. Replying twice, or replying late, does nothing.
- **Reminders are sent at most once.** If a send times out or the server restarts mid-send, the
  reminder is marked *maybe sent* instead of being sent again. You can resend it from the dashboard.
- **Sensitive files stay away from the AI.** A caption with `#sensitive`, `#private` or `#rahasia`
  encrypts the file on disk and skips text extraction. When you ask about a document, its text is
  read in a separate model call without tools, so it never enters the chat history.
- **Only your numbers.** The gateway drops every message from numbers that are not on the
  allowlist before anything else sees it.
- **Your server, your keys.** API keys are encrypted at rest. The dashboard is a static page that
  talks straight to your server. Daily backups contain the database and files, but no secrets.

## Install

You need a Linux server with 1 GB of RAM (any cheap VPS) and a spare WhatsApp number for the bot.

```sh
curl -fsSL https://wagent.faqihhakim.tech/install.sh | sh
```

The installer installs Docker if needed and generates secrets in `/opt/wagent/.env`. It pulls the
prebuilt images (amd64 and arm64), starts everything and prints a link to your dashboard. Then:

1. Open the link and sign in with the password it printed.
2. **WhatsApp**: enter the bot number and type the pairing code on that phone
   (*Linked devices → Link with phone number*).
3. **Access**: add your own number.
4. **Assistant**: connect an LLM (OpenRouter, OpenAI, Groq, Ollama, 9Router, LiteLLM, or any
   OpenAI-compatible API), pick a model and test it.

To upgrade, run the same command again. Your data stays in Docker volumes.

| Option | Meaning |
|---|---|
| `WAGENT_DOMAIN=wa.example.com` | serve on your domain with a free Let's Encrypt certificate (Caddy) |
| `WAGENT_CONVERT=1` | add the LibreOffice converter so `/convert` handles Word, Excel and PowerPoint (~1 GB disk) |
| `WAGENT_PORT=48723` | local port of the API and dashboard |
| `WAGENT_DIR=/opt/wagent` | install directory |
| `WAGENT_REF=v1.2.0` | install a release instead of `main` |
| `WAGENT_BUILD=1` | build images locally instead of pulling them |

Example: `curl -fsSL https://wagent.faqihhakim.tech/install.sh | WAGENT_DOMAIN=wa.example.com sh`

Without a domain, the installer uses [Tailscale](https://tailscale.com) if it is installed
(`https://your-server.your-tailnet.ts.net:48723`, reachable only from your devices). Otherwise it
prints an SSH tunnel command.

### Voice notes

Voice notes use an OpenAI-compatible `/audio/transcriptions` endpoint. Many LLM proxies do not
offer one, so you can set a separate connection under *Assistant → Voice notes and receipts*.
[Groq](https://console.groq.com) has a free tier with `whisper-large-v3-turbo`, which handles
Indonesian well. The audio is deleted right after transcription.

## Choosing a model

wagent includes a benchmark of 30 real-style Indonesian messages. It checks the right tool, valid
arguments, exact amounts and dates, plus latency and tokens:

```sh
cd /opt/wagent && docker compose exec agent python -m app.benchmark gpt-4.1-mini deepseek-chat
```

Results from our server (December 2026):

| Model | Correct | Amounts | Median latency |
|---|---|---|---|
| gpt-6.2-sol | 30/30 | 10/10 | 2.1 s |
| gpt-4.1 | 30/30 | 10/10 | 1.1 s |
| deepseek-v4-flash | 30/30 | 10/10 | 0.8 s |
| claude-haiku-5-5 | 30/30 | 10/10 | 2.0 s |

## FAQ

**Can my number get banned?**
wagent uses [Baileys](https://github.com/WhiskeySockets/Baileys), an unofficial WhatsApp Web
client. WhatsApp does not allow unofficial clients, and any number used this way can be banned.
Risk is low for a personal assistant that only replies to you, but **use a spare number, not
your main one**. wagent never messages anyone who did not message it, and it ignores numbers that
are not allowed.

**Does my data go anywhere?**
Messages go to the LLM provider you configure, and to the transcription provider if you use voice
notes. Nothing goes to the wagent project. If you use a local model through Ollama, nothing leaves
your server.

**What does it cost?**
The server (from ~$4/month) plus LLM usage. A typical message with tools uses about 2–4k input
tokens. The benchmark prints exact token counts for your model.

**How do I back up and restore?**
A backup runs every night (see *System*), and you can download it from the dashboard. To restore,
run `scripts/restore.sh wagent-YYYYMMDD-HHMMSS.tar.gz` in `/opt/wagent`. Keep a copy of `.env`
somewhere safe. Encrypted files cannot be read without its `APP_SECRET`.

**Can I use it in English?**
Yes. The assistant replies in the language you write in, or one you set under *Assistant*.

**WhatsApp says "Connection Closed" while pairing.**
Wait a minute and press *Get pairing code* again. Enter the number in international format
(`62812…`, not `0812…`).

## How it works

```
WhatsApp ── gateway (Node, Baileys) ──► agent (Python, FastAPI) ──► your LLM
                │ allowlist, dedup           │ tools, confirmations, reminder worker
                └── shared files volume ─────┤
                                             └── Postgres (events, money, files, settings)
dashboard (static, no build step) ──► agent admin API
```

- `gateway/`: WhatsApp connection, allowlist, media download.
- `agent/`: the tool loop (`app/agent.py`), features (`schedule.py`, `finance.py`, `files.py`,
  `media.py`, `summary.py`), confirmations (`pending.py`), and the admin API (`api_*.py`).
- `agent/migrations/`: plain SQL, applied in order on start.
- `web/`: the dashboard as plain ES modules, served by the agent and from the website.

## Development

```sh
scripts/test.sh                     # gateway tests + agent tests against a throwaway Postgres
scripts/test.sh tests/test_stage1b.py -k reminder
scripts/mock_wa.py "makan siang 35rb"  # send a fake WhatsApp message to a running agent
```

CI runs the tests on every push. It publishes `ghcr.io/fqih/wagent-agent` and
`ghcr.io/fqih/wagent-gateway` for `main` and `v*` tags.

## License

MIT
