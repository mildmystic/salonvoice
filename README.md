# SalonVoice

[![CI](https://github.com/mildmystic/salonvoice/actions/workflows/ci.yml/badge.svg)](https://github.com/mildmystic/salonvoice/actions/workflows/ci.yml)

An AI voice receptionist for salons, spas and clinics. A caller talks to it in the browser; it answers
questions about services and prices, finds free times, and books, moves or cancels appointments, with
no double bookings.

> **Status:** work in progress. Browser voice agent and booking engine work end to end. Real phone
> calls, a dashboard and deployment are still ahead (see the [roadmap](#roadmap)).
> Demo video: _coming soon_.

## What it does today

- **Talks naturally.** Streaming speech to text, an LLM and text to speech, with interruption handling.
- **Books by voice.** Checks free times per stylist, reads the details back, then books.
- **Moves and cancels** an appointment, but only for the phone number it belongs to, and only outside
  the salon's cancellation window (default 2 hours).
- **Never double books.** The database itself rejects two overlapping appointments for one stylist,
  even if two callers try at the same instant.
- **Respects real schedules.** Per-stylist working hours, breaks and days off, a 10-minute buffer
  between bookings, and the salon's own timezone.
- **Saves every call.** Transcript and per-turn latency (STT / LLM / TTS) go to Postgres.

## How it works

```mermaid
flowchart LR
    A["Browser mic and speaker"] <-->|WebRTC| B["Pipecat pipeline (voice/)"]
    B --> C["Deepgram STT"]
    C --> D["Groq LLM"]
    D --> E["Cartesia TTS"]
    E --> B
    D -->|tool calls| F["SalonTools (voice/salon/tools.py)"]
    F -->|"HTTP + X-API-Key"| G["FastAPI (api/)"]
    G --> H[("Postgres 16")]
    B -->|"transcript + latency"| H
```

Design decisions worth knowing:

- **The LLM never touches the database.** It can only call tools. Tools speak in plain terms
  (service name, `YYYY-MM-DD`, 24-hour time); the code resolves ids and timezones.
- **Confirmation is enforced in code, not in the prompt.** A booking, move or cancel is refused until
  the tool has returned the details to read back, the caller has spoken afterwards, and their reply
  clearly says yes. A model that answers its own question ("Yes.") cannot skip this.
- **Safety lives in the database.** A `btree_gist` exclusion constraint on `(staff_id, time range)`
  makes an overlap impossible, and composite foreign keys keep one salon's data out of another's.
- **The caller's number is not dictated.** On a phone call it comes from caller ID (Phase 3). In the
  browser demo it is `TEST_CALLER_PHONE`, because digits said in groups are easy to mishear.
- **Dates and times are not left to the model.** The prompt carries a two-week calendar, and tool answers include
  the weekday and a ready-to-say time like "7:30 PM", because LLMs miscount days and convert times badly.

## Tech stack

| Part | Choice |
|---|---|
| Voice pipeline | [Pipecat](https://github.com/pipecat-ai/pipecat), Silero VAD, SmallWebRTC |
| Speech to text | Deepgram |
| LLM | Groq, `openai/gpt-oss-20b` (switch in `voice/agent.yaml` with `llm_model`) |
| Text to speech | Cartesia |
| API | FastAPI, SQLAlchemy Core, psycopg 3 |
| Database | Postgres 16 (pgvector image), Alembic migrations |
| Other services | Redis (reserved for later phases) |
| Web | Next.js (scaffold, dashboard planned) |
| Quality | pytest, ruff, pre-commit, GitHub Actions, Docker |

## Quick start

You need: **Docker Desktop**, **Python 3.12+**, **[uv](https://docs.astral.sh/uv/)**, **GNU make**
(Windows: `winget install ezwinports.make`), and free API keys from
[Deepgram](https://deepgram.com), [Groq](https://console.groq.com) and [Cartesia](https://cartesia.ai).
Node 22 is only needed for the `web/` folder.

Commands below are for Windows PowerShell. On macOS or Linux, use `source .venv/bin/activate` and `cp`.

**1. Clone and install**

```powershell
git clone https://github.com/mildmystic/salonvoice.git
cd salonvoice
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r api/requirements-dev.txt -r voice/requirements-dev.txt
```

**2. Configure.** Copy the example file, then fill in your own values. Never commit `.env`.

```powershell
copy .env.example .env
notepad .env
```

| Variable | What it is |
|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Database login (pick a password) |
| `API_KEY` | Secret the bot sends in the `X-API-Key` header. Use a long random value |
| `DEEPGRAM_API_KEY`, `GROQ_API_KEY`, `CARTESIA_API_KEY` | Your provider keys |
| `SALON_ID` | Id of the salon the bot serves (step 4 below) |
| `TEST_CALLER_PHONE` | Phone number the bot assumes for the browser caller, like `+919876543210`. It stands in for caller ID until Phase 3 |
| `API_BASE_URL` | Optional. Defaults to `http://127.0.0.1:8000` |

**3. Start the database and API, create tables, add demo data**

```powershell
make up        # Postgres, Redis, API (:8000) and voice health service (:8001) in Docker
make migrate   # create the tables (Alembic)
make seed      # demo salon "Glow Salon" with two stylists and three services
```

**4. Find the salon id and put it in `.env` as `SALON_ID`**

```powershell
docker compose exec postgres psql -U salon -d salonvoice -c "SELECT id, name FROM salons;"
```

(Use your own `POSTGRES_USER` and `POSTGRES_DB` if you changed them.)

**5. Start the voice agent**

```powershell
make bot
```

The first run downloads Python 3.12 and the voice packages, so it takes a few minutes. Then open
**http://localhost:7860/client**, click **Connect**, allow the microphone, and try:

1. "What services do you have?"
2. "Is a haircut possible tomorrow afternoon?"
3. Give a name, listen to the read-back, say "yes".
4. "What appointments do I have?" then "Move it to Friday at two."
5. "Goodbye."

Stop with `Ctrl+C`. Stop the containers with `make down` (your data stays; `docker compose down -v`
would delete it).

## Using the API directly

Interactive docs: **http://localhost:8000/docs** (enter your `API_KEY` in the `X-API-Key` field of an endpoint to try it).

```bash
curl -H "X-API-Key: YOUR_API_KEY" http://localhost:8000/salons/1/services
```

| Method | Path (under `/salons/{salon_id}`) | Purpose |
|---|---|---|
| GET | `/services`, `/staff` | List services and stylists |
| GET | `/availability?staff_id=&service_id=&day=` | Free start times for a day |
| GET | `/customers/lookup?phone=` | Find a customer |
| POST | `/customers` | Create a customer (one per phone) |
| POST | `/appointments` | Book (409 if the time is taken) |
| GET | `/appointments/upcoming?phone=` | A customer's upcoming appointments |
| POST | `/appointments/{id}/reschedule` | Move one |
| POST | `/appointments/{id}/cancel` | Cancel one |

`GET /health` on ports 8000 and 8001 needs no key.

## Project layout

```
api/        FastAPI service: booking engine, availability rules, migrations, tests
  app/services/availability.py   pure scheduling logic (slots, buffers, breaks)
  app/services/booking.py        booking, cancel, reschedule with row locks
  app/routers/salon.py           HTTP endpoints
  migrations/                    Alembic versions
voice/      Pipecat agent
  bot.py                         the pipeline and tool registration
  agent.yaml                     salon name, greeting, prompt, services, timezone
  salon/                         config, API client, tools, call store, latency
web/        Next.js app (dashboard planned)
infra/      seed.sql demo data
```

Customize the receptionist by editing `voice/agent.yaml` (name, greeting, prompt, timezone, voice, `llm_model`).

## Tests and quality

```powershell
make test      # fast tests, no database needed
make db-test   # full suite incl. database tests (needs make up and make migrate)
make lint      # ruff check and format check
```

There is also a live concurrency test: two callers book the same slot at the same moment and
exactly one must win. It runs against the real API, so it is skipped unless you ask for it:

```powershell
$env:RUN_LIVE_TESTS = "1"
cd api
..\.venv\Scripts\python -m pytest tests\test_concurrency.py -v
```

GitHub Actions runs lint, the API and voice tests, the database tests against a real Postgres, the
Docker builds and the web build on every push and pull request.

## Known limitations

- Latency is about 1 to 1.5 seconds per turn in the browser, mostly speech to text. Real phone
  latency will be tuned in Phase 3.
- The free tiers of Groq, Deepgram and Cartesia have limits, which are fine for a demo but not for
  a real salon.
- The larger Groq model (`gpt-oss-120b`) sometimes produced garbled text after tool calls in testing,
  so `gpt-oss-20b` is the default. The model is one line in `voice/agent.yaml` (`llm_model`).
- English only for now. Hindi and Hinglish come in Phase 4.
- Phone numbers are Indian mobiles (+91, 10 digits) only for now.

## Roadmap

- [x] **Phase 0** Monorepo, Docker Compose, CI, linting, health checks
- [x] **Phase 1** Voice agent in the browser, transcripts and latency saved
- [x] **Phase 2** Booking engine: schema, availability, booking, reschedule and cancel, voice tools
      (admin editing of salons, staff and services is deferred to Phase 5)
- [ ] **Phase 3** Real phone calls (Twilio), caller ID, recording, transfer to a human
- [ ] **Phase 4** Knowledge base (RAG), Hindi and Hinglish, better turn detection
- [ ] **Phase 5** Owner dashboard: calendar, call log, settings
- [ ] **Phase 6** Reminders, notifications and outbound calls
- [ ] **Phase 7** Security, reliability, observability and evals
- [ ] **Phase 8** Deployment, billing, onboarding, pilot salons

The full plan is in [ROADMAP.md](ROADMAP.md).

## Security

- `.env` is git-ignored. If a key is ever committed or pasted somewhere public, rotate it.
- API keys are compared in constant time. Per-key hashing and rate limiting are planned for Phase 7.
- This is a demo project. Do not expose it to the internet without HTTPS and stronger auth.

## Acknowledgements

Built with [Pipecat](https://github.com/pipecat-ai/pipecat), FastAPI, SQLAlchemy and Alembic.

## License

MIT. Add a `LICENSE` file to match.
