# Design & Approach — Quest Video Dialogue Finder

## Problem

Given a media URL and a target dialogue line, find:

1. the exact video frame where the dialogue first appears,
2. its timestamp (`HH:MM:SS.sss`) and frame number,
3. the extracted text, and
4. the corresponding frame as an image.

Reference input: `https://ok.ru/video/248244667877`, dialogue: *"My mind rebels at stagnation"*.

## Approach in one sentence

We **listen** instead of looking: we transcribe the video's audio with word-level
timestamps (faster-whisper), find where the target line is *spoken* with an exact /
fuzzy sliding-window word match, then extract the video frame at that timestamp with OpenCV.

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
                    frame JPEG + DB record (PostgreSQL/Neon, SQLAlchemy/Alembic)
                                        │
                                        ▼
        API response: timestamp · frame number · text · image URL
```

## How the solution determines *where to look*

Speech and on-screen subtitles are synchronised by construction, so the moment a
line is spoken is the moment it appears on screen. The transcript gives us a
global index of *what is said when*, so we never need to scan frames blindly:
the search space collapses from ~100k frames to one timestamp.

## How the relevant frame is determined

1. `timeline.find_timeline()` returns the first window of transcript words equal
   to the normalized query; its first word's `start` time is `t`.
2. `frame.extract_frame()` computes `frame_number = round(t × fps)`, seeks
   directly with `cv2.CAP_PROP_POS_FRAMES`, reads the frame and writes a JPEG.
3. The actual decoded position is read back from OpenCV so the reported
   frame number/timestamp are what is really in the file.

## How the text is extracted

The dialogue text comes from the same speech-recognition pass (whisper), which
makes it robust to burned-in subtitle styling, low contrast or motion blur.
The matched window's words are joined into the reported `matched_text`.

## Robustness to variations

| Variation | Handling |
|---|---|
| Video quality / resolution / fps | Frame lookup uses each video's own fps; audio resampled to 16 kHz mono regardless of source |
| Recognition errors ("rebels" → "rebel's") | Fuzzy fallback: sliding windows of size n-1/n/n+1 scored with `difflib.SequenceMatcher.ratio()`, accepted at ≥ 0.75 |
| Punctuation / casing | All matching happens over `\b\w+\b` lowercase tokens |
| Sites blocking bots | yt-dlp browser impersonation (`chrome`) |
| Missing system tools | Audio decoding uses PyAV (bundled FFmpeg libs), no external `ffmpeg` binary needed |

## Ambiguity & uncertainty handling

* **Exact hit** → reported with `score = 1.0`.
* **Fuzzy hit** → best window above threshold wins; the score is stored/returned
  so callers can judge confidence.
* **No hit ≥ threshold** → API answers `404` with an explicit explanation
  instead of guessing.
* **Not yet processed / not downloaded** → `409` telling the caller to wait or
  submit via `POST /videos`.

## LLM usage disclosure

This project was built with AI coding assistance (interactive coding agent).
The prompts were task descriptions of the kind in this repository's history
("wire these services into a FastAPI API per this problem statement",
"add fuzzy matching robustness", ...). Every design decision above was
reviewed, tested end-to-end against the reference URL, and is explainable:
the pipeline stages map 1:1 onto modules under `services/`.

## Running

```bash
cd backend
uv sync                      # installs deps incl. Python 3.14
uv run alembic upgrade head  # creates schema on the configured DB (.env)
uv run uvicorn main:app --reload
```

Configure `DATABASE_URL` in `backend/.env` (see `.env.example`).

## API

| Method | Route | Purpose |
|---|---|---|
| POST | `/videos` | Register URL, start download+transcription in background |
| GET | `/videos/{id}` | Poll status, metadata and found matches |
| POST | `/search` | `{video_id\|url, query}` → frame result for processed videos |
| POST | `/solve` | One-shot synchronous `{url, query}` → result (problem-statement contract) |
| GET | `/outputs/...` | Static serving of extracted frame images |

### Example

```bash
curl -X POST http://127.0.0.1:8000/solve \
  -H "Content-Type: application/json" \
  -d '{"url": "https://ok.ru/video/248244667877", "query": "My mind rebels at stagnation"}'
```

```json
{
  "timestamp": "00:12:34.567",
  "timestamp_seconds": 754.567,
  "frame_number": 18864,
  "matched_text": "my mind rebels at stagnation",
  "image_url": "/outputs/<video-id>/frames/frame_18864.jpg"
}
```