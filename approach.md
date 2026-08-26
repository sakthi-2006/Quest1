# Quest — Approach: How the Project Works End to End

This document explains **how Quest works end to end** — from a raw media URL and a
dialogue line all the way to the exact video frame where that line appears. Each
stage is tied to the real module in the codebase so you can follow along.

- Companion docs: [`README.md`](README.md) (quick overview) ·
  [`backend/docs/DESIGN.md`](backend/docs/DESIGN.md) (design rationale & robustness).

---

## 1. The problem

Given:
- a **media URL** (any downloadable video, e.g. `https://ok.ru/video/248244667877`), and
- a **dialogue line** (e.g. *"My mind rebels at stagnation"*),

return:
1. the exact **video frame** where the dialogue first appears,
2. its **timestamp** in `HH:MM:SS.sss` format and its **frame number**,
3. the **extracted/match text**, and
4. the **frame image**.

### Why this is hard naively
Videos run at ~25–60 frames per second. A 10-minute video has tens of thousands of
frames. Scanning every frame with a vision model to find one subtitle line is slow,
expensive, and fragile. Quest avoids this entirely by working from the **audio
transcript** instead of the pixels.

### The core insight
Subtitles (burned into a frame) and the audio track are **synchronised by
construction** — the moment a line is *spoken* is the moment it *appears on screen*.
So if we can find *when* the line was spoken, we can jump straight to *where* it is
on the frame. This collapses a ~100,000-frame search into a single timestamp lookup.

---

## 2. System overview

Quest is a Python **FastAPI** service backed by **PostgreSQL**. The heavy lifting
(download, audio extraction, speech transcription) runs in a **background thread** so
the API never blocks while processing a long video.

```
                        ┌────────────────────────────────────────────────┐
 client ──HTTP──►       │  FastAPI  (backend/main.py)                    │
                        │   POST /videos ──register──► background thread │
                        │   POST /solve   ──one-shot sync                │
                        │   POST /search  ──query processed video        │
                        │   GET  /videos/{id} ──poll status              │
                        └────────────────────────────────────────────────┘
                                          │
                                          ▼
                 ┌──────────────────────────────────────────────┐
                 │   services/  (the pipeline)                  │
                 │   downloader → audio → transcription         │
                 │   → timeline match → frame extraction        │
                 └──────────────────────────────────────────────┘
                                          │
                        ┌─────────────────┴─────────────────┐
                        ▼                                   ▼
                 ┌──────────────┐                 ┌────────────────────┐
                 │ PostgreSQL/  │                 │  outputs/ frame JPGs│
                 │ Neon         │                 │  + downloaded media │
                 └──────────────┘                 └────────────────────┘
```

### Project layout (the pieces that matter)

```
backend/
├── main.py                 # FastAPI app, routes, request models
├── db/
│   ├── database.py         # SQLAlchemy engine + session factory
│   ├── models.py           # Video, TranscriptWord, DialogueMatch tables
│   └── repository.py       # data-access helpers
├── services/
│   ├── pipeline.py         # orchestrates download → audio → transcribe
│   ├── downloader.py       # yt-dlp download (bot-resistant)
│   ├── audio.py            # PyAV 16 kHz mono WAV extraction
│   ├── transcription.py    # faster-whisper word-level timestamps
│   ├── timeline.py         # exact + fuzzy word matching
│   ├── dialogue.py         # query → timeline → frame → DB record
│   └── frame.py            # OpenCV metadata + frame extraction
├── migrations/             # Alembic schema migrations
└── static/index.html       # minimal web UI
```

---

## 3. Data model

Three tables (`backend/db/models.py`) capture everything the pipeline produces.

**`videos`** — one row per unique URL.
| Column | Purpose |
|---|---|
| `id` (UUID) | primary key, generated up front |
| `url` | the source URL (unique) |
| `status` | lifecycle: `pending` → `downloading` → `extracting_audio` → `transcribing` → `transcribed` (or `failed`) |
| `file_path`, `audio_path` | where the media/audio live under `outputs/<id>/` |
| `fps`, `frame_count`, `width`, `height`, `duration` | video metadata captured right after download |
| `error` | failure reason, surfaced via the API |

**`transcript_words`** — the word-level timeline, one row per spoken word.
| Column | Purpose |
|---|---|
| `video_id` (FK) | which video |
| `word` | the recognised word text |
| `start_time`, `end_time` | float seconds from whisper |

This is what turns "search for a phrase" into "find a window of rows."

**`dialogue_matches`** — one row per query answered.
| Column | Purpose |
|---|---|
| `video_id` (FK) | which video |
| `query_text` | the original query |
| `matched_text` | the words actually matched |
| `start_time`, `end_time` | speech span in seconds |
| `frame_number`, `frame_timestamp` | the extracted frame position |
| `frame_path` | on-disk JPEG path |

Caching is a side effect of this schema: a repeated query hits the existing
`dialogue_matches` row instead of re-running the pipeline.

---

## 4. API surface

All routes live in `backend/main.py`.

| Method | Route | Behaviour |
|---|---|---|
| `POST` | `/videos` | Register a URL, kick off background processing, return `video_id` + poll URL |
| `GET` | `/videos/{id}` | Poll status, video metadata, all stored matches |
| `POST` | `/search` | `{video_id \| url, query}` → frame result for an already-processed video |
| `POST` | `/solve` | One-shot synchronous `{url, query}` → frame result (the problem-statement contract) |
| `GET` | `/outputs/...` | Static file serving of frame images |
| `GET` | `/app` | Minimal web UI |

There are **two distinct request flows**, both converging on the same pipeline
stages. The next section walks through each stage once.

---

## 5. The pipeline, stage by stage

The pipeline is orchestrated by `backend/services/pipeline.py` (processing) and
`backend/services/dialogue.py` (query → frame). Stages 1–4 run **once per video**;
stages 5–6 run **per query**.

### Stage 1 — Intake (`main.py`)

When `POST /videos` receives a URL, `submit_video` looks it up in `videos`. If it is
new, a row is created with `status = pending` and a fresh UUID. If a previous run
failed, the status is reset so a retry can succeed. The function then hands the work
to a **daemon thread** (`_start_processing`) and immediately returns:

```json
{
  "video_id": "9f92497b-…",
  "status": "pending",
  "processing_started": true,
  "poll": "/videos/9f92497b-…"
}
```

The client polls `GET /videos/{id}` until `status` becomes `transcribed` (or
`failed`). A lock + in-memory set prevents the same video from being processed twice
at once.

For the one-shot `POST /solve` flow, `_run_search` calls the same stages **inline**
and returns the result in the HTTP response.

### Stage 2 — Download (`services/downloader.py`)

The pipeline calls `download_video(url, output_dir)` → **yt-dlp** downloads the file
into `outputs/<video_id>/`. To defeat sites that block non-browser clients, the
downloader impersonates a **Chrome browser** via yt-dlp's extractor-args. Once the
file exists, `get_video_metadata` (OpenCV) reads `fps`, frame count, dimensions and
duration, and stores them on the `videos` row.

**Key property:** the pipeline is *idempotent* — if `file_path` already exists, the
download is skipped, so re-runs recover rather than redo work.

### Stage 3 — Audio extraction (`services/audio.py`)

Quest operates on speech, so the video's audio track must be isolated. PyAV (which
bundles FFmpeg's decode libraries — **no external `ffmpeg` binary needed**) opens the
video, extracts the audio stream, and re-encodes it to a canonical **16 kHz mono
WAV** file.

Normalisation matters: every source video may have a different codec, sample rate,
or channel count; a fixed 16 kHz mono input keeps the downstream transcription
behaviour consistent regardless of the source.

### Stage 4 — Transcription (`services/transcription.py`)

The WAV is fed to **faster-whisper** using the `small` multilingual model, quantized
to **int8** so it runs comfortably on CPU. The critical output is not just text but
**word-level timestamps**:

```
[{'word': 'my',      'start': 754.16, 'end': 754.32},
 {'word': 'mind',    'start': 754.32, 'end': 754.54},
 {'word': 'rebels',  'start': 754.54, 'end': 754.86},
 {'word': 'at',      'start': 754.86, 'end': 754.98},
 {'word': 'stagnation', 'start': 754.98, 'end': 755.48}]
```

Each word is stored as a `transcript_words` row under the video. This is the global
index that makes later searches fast — transcription is done **once per video**, and
every subsequent query reuses it.

### Stage 5 — Matching (`services/timeline.py` + `services/dialogue.py`)

Given a query line, `find_timeline` normalises it to lowercase word tokens
(`\b\w+\b`). It then searches the stored transcript:

1. **Exact match** — a sliding window over the transcript words equal to the query
   sequence. First hit wins, `score = 1.0`.
2. **Fuzzy fallback** — if the exact sequence is missing (whisper misheard a word,
   e.g. *"rebel's"* for *"rebels"*), sliding windows of size `n-1`, `n`, `n+1` are
   scored against the query with `difflib.SequenceMatcher.ratio()`. The best window
   at or above **0.75** is accepted with its score; otherwise `None` → the API
   returns `404` with an explanation rather than guessing.

The matched window's `start_time` is the moment the dialogue is spoken — and
therefore the moment it appears on screen.

### Stage 6 — Frame extraction (`services/frame.py`)

`extract_frame` computes the target frame from the video's own `fps`
(`frame_number = round(start_time × fps)`), then **seeks directly** with OpenCV's
`CAP_PROP_POS_FRAMES` — no scanning. It reads the *actually decoded* frame position,
writes a `frame_<n>.jpg` into `outputs/<video_id>/frames/`, and stores a
`dialogue_matches` row. Because it reads the real position back from OpenCV, the
reported frame number/timestamp reflect what is really in the file.

### Stage 7 — Response

The API assembles the result, formatting the timestamp as `HH:MM:SS.sss`:

```json
{
  "timestamp": "00:12:34.567",
  "timestamp_seconds": 754.567,
  "frame_number": 18864,
  "matched_text": "my mind rebels at stagnation",
  "image_url": "/outputs/9f92497b-…/frames/frame_18864.jpg"
}
```

The frame image is served statically under `/outputs`.

---

## 6. A concrete end-to-end example

Putting the stages together with the reference problem:

> URL: `https://ok.ru/video/248244667877` · Query: *"My mind rebels at stagnation"*

| Step | What happens | Where |
|---|---|---|
| 1 | Client `POST /solve` with `{url, query}` | `main.py:_run_search` |
| 2 | URL resolved to a `videos` row; if absent, created | `db/repository.py` |
| 3 | Video downloaded to `outputs/<id>/video.mp4` | `downloader.py` |
| 4 | Audio decoded → `outputs/<id>/audio.wav` (16 kHz mono) | `audio.py` |
| 5 | Whisper transcribes → ~each word gets start/end times; rows stored | `transcription.py` |
| 6 | `find_timeline` locates *"my mind rebels at stagnation"* (start ≈ 754.16 s) | `timeline.py` |
| 7 | `extract_frame` seeks to `round(754.16 × fps)` and writes the JPEG | `frame.py` |
| 8 | Match row persisted; response returned with `00:12:34.567`, frame no., image URL | `main.py` |

### The async variant (for slow networks / long videos)

```bash
# 1. Register — processing starts in a background thread
curl -X POST http://127.0.0.1:8000/videos \
  -H "Content-Type: application/json" \
  -d '{"url": "https://ok.ru/video/248244667877"}'

# 2. Poll status
curl http://127.0.0.1:8000/videos/<video_id>
# status: pending → downloading → extracting_audio → transcribing → transcribed

# 3. Search once transcribed (fast — only stages 5–7 run)
curl -X POST http://127.0.0.1:8000/search \
  -H "Content-Type: application/json" \
  -d '{"video_id": "<video_id>", "query": "My mind rebels at stagnation"}'
```

---

## 7. Robustness & edge cases

| Situation | How Quest handles it |
|---|---|
| Speech recognition error (`rebel's` vs `rebels`) | Fuzzy sliding-window match via `difflib` at ≥ 0.75 score |
| Punctuation / casing differences | All matching over lowercase `\b\w+\b` tokens |
| Site blocks bots | yt-dlp with Chrome browser impersonation |
| Missing system `ffmpeg` | Audio decoded with PyAV's bundled libraries |
| Question appears elsewhere earlier | First (earliest) matching window wins |
| No match at all | `404` with explicit explanation — never a guess |
| Query on an unprocessed video | `409` telling the client to submit/wait |
| Repeated identical query | Cached `dialogue_matches` row returned instantly |
| Mid-pipeline failure | Status set to `failed` with the error stored; a retry resets and resumes |
| Idle Postgres/Neon connections | Long stages `commit()` before heavy work so idle-in-transaction timeouts can't kill the session |

---

## 8. How correctness is verified

The `backend/tests/` suite covers each stage in isolation:

- `test_downloader.py` — URL → file
- `test_audio.py` — file → 16 kHz mono WAV
- `test_transcription.py` — WAV → word-level timestamps
- `test_timeline.py` — exact + fuzzy matching, thresholds, window sizes
- `test_dialogue.py`, `test_frame.py` — query → frame, seek/read accuracy
- `test_pipeline.py` — full orchestration
- `test_repository.py`, `test_transcript_repository.py`, `test_db.py` — data layer

```bash
cd backend
uv run pytest
```

The system has also been exercised end to end against the reference URL, confirming
the reported frame number/timestamp match what is actually decoded from the file.

---

## 9. Summary (the short version)

1. **Listen, don't look.** Transcribe the audio once, with word timestamps.
2. **Match the words** (exactly, or fuzzily) to find *when* the line is spoken.
3. **Jump to the frame** at that moment via `round(t × fps)`.
4. **Return** timestamp + frame number + frame image — and cache both the transcript
   and the match so future queries are near-instant.