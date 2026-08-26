# Quest — Video Dialogue Finder

> Given a **media URL** and a **dialogue line**, find the exact video frame where
> that line appears — with its `HH:MM:SS.sss` timestamp, frame number, the
> extracted text and the frame image.

Instead of scanning thousands of frames blindly, Quest **listens**: it transcribes
the video's audio with word-level timestamps, matches the target line in the
transcript, then seeks the video directly to the exact frame at that moment.

Reference input: `https://ok.ru/video/248244667877` → *"My mind rebels at stagnation"*

---

## How it works

```
media URL ──► yt-dlp download ──► PyAV audio decode (16 kHz mono WAV)
                                        │
                                        ▼
                            faster-whisper "small" (int8, CPU)
                            word-level timestamps
                                        │
                                        ▼
              exact match ──miss──► fuzzy sliding-window match
              (normalized words)     (difflib ratio ≥ 0.75,
                                      window sizes n-1/n/n+1)
                                        │
                                        ▼
                first-match start_time ──► OpenCV frame seek
                                           frame_number = round(t × fps)
                                        │
                                        ▼
                   frame JPEG + DB record (PostgreSQL, SQLAlchemy/Alembic)
                                        │
                                        ▼
      API response: timestamp · frame number · text · image URL
```

Speech and on-screen subtitles are synchronised by construction, so the moment a
line is *spoken* is the moment it *appears on screen*. The transcript turns the
search space from ~100k frames into a single timestamp.

> See [`backend/docs/DESIGN.md`](backend/docs/DESIGN.md) for the full design,
> robustness strategy and uncertainty handling.

---

## The approach, end to end

**Step 1 — Intake.** The user submits a media URL (and optionally a dialogue query).
The API registers the video in PostgreSQL with a fresh UUID and starts processing in a
background daemon thread, so long-running work never blocks the server. Clients poll
`GET /videos/{id}` to watch progress.

**Step 2 — Download.** `yt-dlp` downloads the video file. Because many sites block
datacenter or bare HTTP requests, the downloader uses Chrome browser impersonation so
the request looks like an ordinary browser session.

**Step 3 — Audio extraction.** Speech, not pixels, is the key to the whole design.
PyAV (which bundles FFmpeg's decoding libraries, so no external `ffmpeg` binary is
needed) decodes the video's audio track and re-samples it to a canonical **16 kHz mono
WAV**. This normalises every source regardless of its original codec, sample rate, or
channel count.

**Step 4 — Transcription.** `faster-whisper` runs the `small` multilingual model
(quantized to int8 for speed on CPU) over the WAV. Crucially, we keep **word-level
timestamps** — every word is stored with its start and end time.

**Step 5 — Indexing.** Each word, its offset, and its timing are stored in PostgreSQL
as the video's *timeline*. Transcription happens once per video; every later search
reuses this index, and repeated queries are served from cache.

**Step 6 — Matching.** Given a dialogue line, the query is normalised to lowercase word
tokens. The engine first looks for an exact contiguous window in the timeline. If that
fails — whisper can mishear, e.g. *"rebel's"* for *"rebels"* — it falls back to fuzzy
sliding-window matching using `difflib`'s sequence ratio over window sizes n−1, n, n+1,
accepting the best window at or above a 0.75 threshold. The match's score is kept so
callers can judge confidence; if nothing clears the threshold the API returns a `404`
with an explanation instead of a guess.

**Step 7 — Frame extraction.** The first word of the matched window has a start time
`t`. OpenCV opens the video and computes `frame_number = round(t × fps)`, then seeks
directly with `CAP_PROP_POS_FRAMES` — no blind scanning of ~100k frames. The actually
decoded position is read back, so the reported frame number and timestamp reflect
reality.

**Step 8 — Persistence & response.** The frame is written as a JPEG under
`outputs/<video_id>/frames/`, and a match record (query, matched text, timestamp, frame
number, frame path, score) is stored. The API returns the timestamp as `HH:MM:SS.sss`,
the frame number, the matched text, and the frame image URL — served statically under
`/outputs`.

**Why this works.** Spoken dialogue and on-screen subtitles are synchronised by
construction, so *when* a line is spoken is *where* it appears on screen. The
transcript turns a ~100k-frame search into a single timestamp — we **listen instead of
look**.

---

## Features

- **Word-level transcript index** — every video is transcribed once, then all
  dialogue searches reuse the stored timeline.
- **Exact + fuzzy matching** — punctuation/casing-insensitive token matching, with
  a `difflib`-based fuzzy fallback for recognition errors (`score` of the match
  is returned so callers can judge confidence).
- **Frame-exact extraction** — OpenCV seeks directly to the matched timestamp and
  reports the frame number that's actually decoded from the file.
- **Async processing API** — long downloads/transcriptions run in a background
  thread; clients poll for status.
- **Caching** — repeated searches for the same query on the same video are served
  instantly from the database.
- **Simple web UI** — served at `/app` for convenience.
- **No external `ffmpeg` binary required** — audio decoding uses PyAV's bundled
  FFmpeg libraries.
- **Bot-friendly downloads** — `yt-dlp` with Chrome browser impersonation for
  sites that block bots.

---

## Tech stack

| Layer | Technology |
|---|---|
| API | [FastAPI](https://fastapi.tiangolo.com/) + Uvicorn |
| Transcription | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (`small`, int8, CPU) |
| Video / audio | `yt-dlp`, PyAV, OpenCV |
| Database | PostgreSQL (Neon-compatible) via SQLAlchemy 2 + Alembic |
| Dependency management | [uv](https://docs.astral.sh/uv/) (`uv.lock`), Python ≥ 3.14 |

## Repository layout

```
.
├── backend/
│   ├── main.py                # FastAPI app + routes
│   ├── db/                    # SQLAlchemy models & repository layer
│   ├── services/              # pipeline: download → audio → transcribe → match → frame
│   │   ├── pipeline.py        #   orchestrates the full flow
│   │   ├── downloader.py      #   yt-dlp download
│   │   ├── audio.py           #   PyAV 16 kHz mono WAV extraction
│   │   ├── transcription.py   #   faster-whisper word-level timestamps
│   │   ├── timeline.py        #   word-level search (exact + fuzzy)
│   │   ├── dialogue.py        #   query → timeline → match
│   │   └── frame.py           #   OpenCV frame extraction
│   ├── migrations/            # Alembic schema migrations
│   ├── static/index.html      # minimal web UI
│   ├── tests/                 # pytest suite
│   ├── docs/DESIGN.md         # design & approach write-up
│   └── .env.example
└── test/                      # standalone exploratory scripts
```

---

## Getting started

### Prerequisites

- Python **3.14+**
- [uv](https://docs.astral.sh/uv/) (fast and reliable Python env/dependency manager)
- A PostgreSQL database — [Neon](https://neon.tech) free tier works well

### Setup

```bash
cd backend
cp .env.example .env   # fill in your PostgreSQL credentials
uv sync                # create venv + install dependencies
uv run alembic upgrade head   # create the schema
uv run uvicorn main:app --reload
```

The API is then live at <http://127.0.0.1:8000>.

- Interactive API docs: <http://127.0.0.1:8000/docs>
- Minimal web UI: <http://127.0.0.1:8000/app>

### Configuration (`.env`)

```bash
PGHOST='your-neon-endpoint-pooler.aws.neon.tech'
PGDATABASE='neondb'
PGUSER='neondb_owner'
PGPASSWORD='your-password'
PGSSLMODE='require'
PGCHANNELBINDING='require'

# Full connection string used by SQLAlchemy / Alembic
DATABASE_URL='postgresql+psycopg://USER:PASSWORD@HOST/DATABASE?sslmode=require&channel_binding=require'
```

First run downloads the <100 MB `small` Whisper model automatically.

---

## API

| Method | Route | Purpose |
|---|---|---|
| POST | `/videos` | Register a URL and start download + transcription in the background |
| GET | `/videos/{id}` | Poll processing status, video metadata and stored matches |
| POST | `/search` | `{video_id \| url, query}` → frame result for an already-processed video |
| POST | `/solve` | One-shot synchronous `{url, query}` → frame result |
| GET | `/outputs/...` | Static serving of extracted frame images |
| GET | `/app` | Minimal web UI |

### One-shot solve (problem-statement contract)

```bash
curl -X POST http://127.0.0.1:8000/solve \
  -H "Content-Type: application/json" \
  -d '{"url": "https://ok.ru/video/248244667877", "query": "My mind rebels at stagnation"}'
```

Example response:

```json
{
  "match_id": "…",
  "query": "My mind rebels at stagnation",
  "matched_text": "my mind rebels at stagnation",
  "timestamp": "00:12:34.567",
  "timestamp_seconds": 754.567,
  "start_time_seconds": 754.16,
  "end_time_seconds": 755.48,
  "frame_number": 18864,
  "image_url": "/outputs/9f92497b-947f-4480-9236-7702c792518e/frames/frame_18864.jpg"
}
```

### Async flow (for long videos)

```bash
# 1. Submit the URL — processing starts in the background
curl -X POST http://127.0.0.1:8000/videos \
  -H "Content-Type: application/json" \
  -d '{"url": "https://ok.ru/video/248244667877"}'

# 2. Poll for status (downloading → extracting_audio → transcribing → transcribed)
curl http://127.0.0.1:8000/videos/<video_id>

# 3. Search once processing is done
curl -X POST http://127.0.0.1:8000/search \
  -H "Content-Type: application/json" \
  -d '{"video_id": "<video_id>", "query": "My mind rebels at stagnation"}'
```

### Status codes

| Code | Meaning |
|---|---|
| `200` | Match found (or video metadata returned) |
| `404` | No match ≥ fuzzy threshold, or video not found — error explains which |
| `409` | Video not processed yet — wait or submit via `POST /videos` |
| `422` | Missing `video_id` / `url` / `query` |

---

## Running tests

```bash
cd backend
uv run pytest
```

The suite covers the downloader, audio extraction, transcription, timeline
matching, frame extraction, the full pipeline, the repository layer and the DB
models.

---

## Documentation

- **[`backend/docs/DESIGN.md`](backend/docs/DESIGN.md)** — design & approach,
  robustness to variations, ambiguity handling, and an end-to-end example.

## Notes

- Extracted frames, downloads and audio are stored under `backend/outputs/`
  (git-ignored) and served from `/outputs`.
- This project was built with AI coding assistance; every stage maps directly to
  a module under `backend/services/` and was tested end-to-end against the
  reference URL. See the disclosure in [`DESIGN.md`](backend/docs/DESIGN.md).
