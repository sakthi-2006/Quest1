# PROMPTS.md

**Development prompt log — Dialogue Frame Finder**

This file documents the prompts used to build this project with an AI coding
assistant. It is a record of *how the system was actually developed*: what was
asked, in what order, and why.

---

## How to read this file

- Prompts are grouped into **phases**, in the order they were actually used.
- Each phase says **what it produced** so you can trace a prompt to a file.
- Prompts marked **↻ reused** were run several times with different inputs.
- Section 13 lists the **debugging prompts** — real bugs, real fixes.
- Section 14 lists the **prompt patterns** that worked, and the ones that didn't.

> **Rule I followed throughout:** never ask for "the whole project". Ask for one
> module, with its inputs, outputs, error cases and tests spelled out. Every
> vague prompt I tried produced code I had to throw away.

---

## Phase 0 — Understand the problem before writing code

**0.1 — Restate the problem back to me**

```
I have a computer-vision assignment. Read this problem statement and before
writing any code, tell me back:

1. What exactly the system must output (be literal — list every field)
2. Which parts are hard and which parts are trivial
3. What is ambiguous or under-specified in the brief
4. What the evaluator is most likely testing

Do not propose an architecture yet. I want to know if we agree on the problem.

<paste problem statement>
```

*Produced:* the realisation that the hard word is **"first"** — that finding
*where* text appears is easy, and finding the *earliest frame* is a different,
harder problem.

**0.2 — Force the design decision into the open**

```
The brief says "find the first frame where the dialogue appears". But a caption
fades in over ~20 frames, and a spoken line has a start and an end.

Give me the 2-3 defensible definitions of "first frame", the argument for each,
and which one you'd pick for this assignment. I need to be able to defend this
choice in an interview, so tell me the trade-off, not just the answer.
```

*Produced:* the documented output policy — report the earliest timestamp where
the **complete** phrase is matched, exposed as a configurable threshold rather
than a hidden assumption.

**0.3 — Choose the architecture**

```
Two possible approaches for locating a dialogue line in a video:

A) OCR every sampled frame and text-match the on-screen subtitles
B) Transcribe the audio with Whisper (word-level timestamps), match the text
   in the transcript, then convert the timestamp to a frame number

Compare them on: accuracy, speed, robustness to video quality, and what
happens when the dialogue is spoken but not displayed. Recommend one for this
brief and tell me the specific weakness of your recommendation.
```

*Produced:* the audio-first architecture. Whisper gives millisecond word
timestamps for the whole video in one pass, which is dramatically cheaper than
OCR-ing thousands of frames — and the brief's dialogue is spoken.

---

## Phase 1 — Project skeleton

**1.1 — Scaffold with a clear module boundary**

```
Set up a Python backend project with this structure:

backend/
  main.py                 FastAPI app — routes only, no logic
  services/
    downloader.py         URL -> local video file
    audio.py              video -> 16kHz mono wav
    transcription.py      wav -> segments with word timestamps
    dialogue.py           transcript + query -> best match
    timeline.py           timestamp <-> frame number
    frame.py              video + frame number -> saved jpg
    pipeline.py           orchestrates the above
  db/
    database.py, models.py, repository.py
  tests/

Rules:
- Every service is independently importable and testable. No service imports
  another service except pipeline.py.
- main.py contains NO business logic — it validates input and calls pipeline.
- Use uv for dependency management, pyproject.toml, Python 3.10+.

Generate the folder structure, pyproject.toml and empty module stubs with
docstrings stating each module's single responsibility. No implementation yet.
```

*Produced:* `backend/` tree, `pyproject.toml`, module stubs.

**1.2 — Centralise configuration**

```
Create a config module. Every threshold, path, model name and magic number in
this project must live there and nowhere else — I don't want to find "0.75"
hardcoded in three different files.

Include: whisper model size, fuzzy match threshold, output directory, audio
sample rate, download format, request timeouts.

Each value should be overridable by environment variable. Add a validate()
that raises on nonsensical combinations at startup rather than failing halfway
through a job.
```

---

## Phase 2 — Video download

**2.1 — Downloader with typed errors**

```
Implement services/downloader.py.

Input: a video URL (YouTube, or any yt-dlp supported site).
Output: path to the downloaded video file.

Requirements:
- Use yt-dlp
- Cache: if this URL was already downloaded, return the existing file
- Cap resolution at 720p — we don't need 4K for frame extraction
- Store into outputs/<video_id>/video.mp4

Error handling — I want SEPARATE exception classes, not one generic one:
  InvalidURLError        the string isn't a usable URL
  NetworkError           timeout, DNS, 5xx
  UnsupportedFormatError extractor ran but no downloadable stream
  DownloadFailedError    yt-dlp ran but produced no file

Map yt-dlp's single generic exception onto these by inspecting the message,
so the API can return a different, actionable message for each case.
```

**2.2 — Player-client fallback ↻ reused**

```
This video URL fails with "This video is not available" but it plays fine in a
browser:

<url>

yt-dlp's default player client is being blocked. Add a fallback chain to
downloader.py that retries the extraction with different player clients —
android, then ios, then the default — and returns the first that succeeds.
Log which client worked so I can see it in the output.
```

*Produced:* the android-client fallback. This was a real blocker — the video
existed, the default extractor just couldn't reach it.

---

## Phase 3 — Audio extraction

**3.1**

```
Implement services/audio.py.

Extract the audio track from a video file to 16kHz mono 16-bit PCM WAV using
ffmpeg — that's exactly the format Whisper expects, so no resampling later.

Requirements:
- Return None (not an exception) if the video has no audio stream. Check with
  ffprobe first.
- Cache the extracted wav; don't re-extract on a second run.
- Raise AudioExtractionError with ffmpeg's actual stderr on failure — a bare
  "extraction failed" tells me nothing when I'm debugging.
```

---

## Phase 4 — Transcription

**4.1 — Whisper with word timestamps**

```
Implement services/transcription.py using faster-whisper.

Critical: enable word_timestamps=True. The whole project depends on knowing
when each WORD was spoken, not just each segment — segment timestamps are too
coarse to pick a frame from.

Return a structured transcript: a list of segments, each with start, end, text,
and a list of words each with their own start/end.

Also:
- Enable VAD filtering to skip silence
- Make the model size configurable (tiny/base/small/medium) — default to base
- Log the detected language and its probability
- Use dataclasses for the return type, not raw dicts
```

**4.2 — Persist the transcript**

```
Transcribing a 30-minute video takes minutes on CPU. I don't want to redo it
every time the user searches a different phrase in the same video.

Add a transcript repository: store the full transcript in the database keyed
by video_id, and have the pipeline reuse it if it already exists.

Include a video status field (pending / downloading / transcribing /
transcribed / failed) so the API can report progress instead of just hanging.
```

*Produced:* `db/repository.py`, transcript caching, the `status` field — this
is what makes the second search on a video instant.

---

## Phase 5 — Dialogue matching (the core algorithm)

**5.1 — Fuzzy matcher**

```
Implement services/dialogue.py — given a transcript and a search query, find
where that dialogue occurs.

The matching must be tolerant, because:
- Whisper mishears words ("wild" for "wind")
- The user types from memory and gets it slightly wrong
- Punctuation and capitalisation never match exactly

Implement:
1. A normalizer: lowercase, strip punctuation, collapse whitespace, normalize
   unicode quotes and dashes
2. A sliding window over the transcript's WORD stream — window size near the
   query's word count, plus/minus a couple of words for missed words
3. RapidFuzz scoring on each window
4. Return the best window above a threshold, with its start and end timestamps

Return a dataclass with: matched_text, score, start_time, end_time.
Return None if nothing clears the threshold — do NOT return a bad match.
```

**5.2 — Which RapidFuzz scorer? ↻ this one mattered**

```
Explain the difference between ratio, partial_ratio, token_sort_ratio and
WRatio for my case, where I'm matching a short query against a window of a
longer transcript.

Then tell me which to use, or whether to blend several — and if blending, what
weights and why. Show me a concrete example where each one succeeds and where
each one fails.
```

*Produced:* the reasoning behind the scoring choice, and understanding of why
a single scorer isn't enough when the surrounding text is noisy.

**5.3 — Guard against a partial match**

```
Problem: if the user searches "the wind goes first" and the transcript contains
"the wind", partial_ratio scores that near-perfect because it's a perfect
SUBSTRING. But it's not the line.

Add a word-coverage check alongside the similarity score: what fraction of the
query's words actually appear in the matched window. Gate on BOTH — a match
needs high similarity AND high coverage.

Then write me test cases proving a partial phrase is rejected while a genuine
match with one misheard word is accepted.
```

---

## Phase 6 — Timestamp to frame

**6.1**

```
Implement services/timeline.py — convert between timestamps and frame numbers.

Include:
- timestamp_to_frame(seconds, fps) -> int
- frame_to_timestamp(frame, fps) -> float
- format_timestamp(seconds) -> "HH:MM:SS.mmm"   (the exact output format the
  brief requires)
- parse_timestamp("00:01:12.233") -> 72.233

Two things to get right:
1. Use round(), not int(). A timestamp a hair below a frame boundary must not
   report the previous frame.
2. Round to milliseconds BEFORE splitting into h/m/s, so 59.9996 formats as
   00:01:00.000 and not 00:00:59.1000.

Write tests for both edge cases.
```

**6.2 — Frame extraction**

```
Implement services/frame.py.

Given a video path and a timestamp, extract that exact frame and save it as a
JPEG to outputs/<video_id>/frames/frame_<number>.jpg.

Use OpenCV. Seek to the frame, verify the frame you got back is the frame you
asked for, and return both the saved path and the actual frame number.

Store the path RELATIVE to the project root, not absolute — it goes into an
API response and gets served as a URL.
```

*The last line was added after the absolute-path bug in §13.2 — worth stating
up front on any file that produces a path used by a web layer.*

---

## Phase 7 — Pipeline orchestration

**7.1**

```
Implement services/pipeline.py. It orchestrates and contains no algorithms —
I should be able to read it top to bottom and see the whole flow.

Flow:
  download -> extract audio -> transcribe -> match dialogue -> frame number
  -> extract frame -> persist result

Requirements:
- Skip any step whose output already exists (downloaded video, cached
  transcript, previously extracted frame)
- Update the video's status in the DB as it moves through the stages
- If dialogue matching finds nothing, return a "not found" result with the
  closest near-miss and its score — never raise, and never invent a match
- Add an optional progress callback so a UI can show which stage is running
```

**7.2 — The caching decision**

```
Right now every search re-runs the pipeline. Add a match cache: if this exact
(video_id, query) pair was searched before, return the stored result and set
cached=true in the response.

But think about it first — tell me what could go stale in that cache and
whether we need an invalidation strategy, before you write the code.
```

---

## Phase 8 — Database

**8.1**

```
Set up SQLAlchemy with SQLite.

Models:
  Video          id, url, title, file_path, audio_path, duration, fps,
                 frame_count, status, created_at
  Transcript     video_id, full text, segments as JSON
  DialogueMatch  id, video_id, query, matched_text, timestamp_seconds,
                 start_time, end_time, frame_number, frame_path, score

Add a repository layer so services never touch the session directly.
Include a session context manager that commits on success and rolls back on
exception.
```

---

## Phase 9 — API

**9.1 — Endpoints**

```
Build the FastAPI app in main.py.

POST /videos      { url }             -> starts download+transcribe, returns
                                         video_id immediately (background task)
GET  /videos/{id}                     -> status and metadata
POST /search      { video_id, query } -> the dialogue match result
GET  /outputs/... -> static file serving for extracted frames

Requirements:
- Pydantic models for every request and response
- Return the RIGHT status codes: 404 unknown video, 409 still transcribing,
  422 invalid input, 200 found
- The search response must include: matched_text, timestamp (HH:MM:SS.mmm),
  timestamp_seconds, frame_number, image_url, and cached
- Long jobs run as background tasks so the request doesn't time out
- main.py stays thin — validate, call pipeline, serialize
```

**9.2 — Serialization helper**

```
Add a serialize_match() helper that converts a DialogueMatch DB row into the
API response shape.

It must convert the stored frame path into a web URL of the form
/outputs/<video_id>/frames/frame_N.jpg — and it must do that defensively: if
the stored path is absolute, or uses Windows backslashes, still produce a
correct forward-slash URL. Never leak a filesystem path into an API response.
```

---

## Phase 10 — Frontend

**10.1**

```
Build a single-page frontend served at /app. Plain HTML/CSS/JS in one file —
no build step, no framework, no npm.

Two inputs: video URL and dialogue text. One button.

It should show:
- Which pipeline stage is running, with progress
- The result: timestamp, frame number, matched text, similarity score
- The extracted frame image
- A clear message when nothing is found

Poll the status endpoint while a job runs. Handle the error cases visibly —
if the backend returns 409 because transcription is still running, say that in
plain language rather than showing a spinner forever.
```

---

## Phase 11 — Testing

**11.1 — Test the pure logic first**

```
Write pytest tests for services/dialogue.py and services/timeline.py.

These are pure functions, so test them exhaustively with no video files:

dialogue:
- exact match
- one misheard word ("wild" vs "wind")
- punctuation and capitalisation differences
- partial query that should be REJECTED
- unrelated text that must not match
- empty query and empty transcript

timeline:
- known timestamp/fps/frame triples
- round-trip conversion
- the rounding edge cases (59.9996 -> 00:01:00.000)
- zero and negative fps rejected
```

**11.2 — Tests for I/O modules**

```
Write tests for downloader, audio, frame, transcription and the repository.

Mock the external tools — don't download a real video or run real Whisper in
the test suite. Test that:
- an invalid URL raises InvalidURLError before any network call
- a network failure maps to NetworkError, not a generic exception
- the cache path is taken when the file already exists
- the repository round-trips a match correctly
```

**11.3 — Ground truth without watching the video**

```
The brief says a human must not watch the video to find the answer. That also
means I can't verify my own output by watching it.

Write a script that generates a test video with KNOWN ground truth — use
ffmpeg to render a spoken line or on-screen text starting at an exact second.
If the text appears at 12.0s in a 25fps video, the answer must be frame 300.

Then write an end-to-end test that runs the full pipeline against that fixture
and asserts the exact frame number.
```

---

## Phase 12 — Documentation

**12.1**

```
Write README.md covering: problem statement, features, architecture, install,
usage, example command, example output, project structure, dependencies,
limitations, and design decisions.

For the design decisions section, don't just say what I did — say what the
alternative was and why I rejected it. That's the part an evaluator reads.
```

**12.2**

```
Write approach.md explaining the system end to end: problem understanding,
architecture, each pipeline stage, the matching algorithm, the confidence
model, ambiguity handling, performance, failure cases, and possible
improvements.

Write it so I could hand it to someone who has never seen the code and they'd
understand every decision. Include the numbers — actual timings, actual
thresholds, actual test results.
```

---

## Phase 13 — Debugging (the real ones)

> These are the most useful prompts in this file. Each is a bug that actually
> occurred, with the prompt that fixed it.

**13.1 — Video refuses to download**

```
This URL fails with "This video is not available" but plays fine in Chrome:
<url>

Before changing any code: diagnose WHY. Is it the extractor, geo-blocking,
age-gating, or the player client? Show me the yt-dlp output that proves it.
Then fix it.
```

*Root cause:* default player client blocked. *Fix:* android-client fallback.

**13.2 — Broken image URL**

```
My /search response returns:

  "image_url": "/C:/Users/HP/Downloads/.../frames/frame_2167.jpg"

That 404s in the browser. An absolute Windows path is leaking into the API
response.

Find where the absolute path is being stored — I think yt-dlp is returning an
absolute filepath and we're persisting it as-is. Fix it in two places:
1. Store paths relative to the project root
2. Make the serializer defensive, so ANY stored path shape still produces a
   correct /outputs/... URL

Then verify the image actually serves with HTTP 200.
```

*This is a good bug to describe in an interview: the fix belongs in both the
producer and the consumer, because defending only one leaves the other fragile.*

**13.3 — Unicode crash in logging**

```
The pipeline crashes when the transcript contains Hindi text. It looks like
the logger can't encode the characters on Windows.

Fix the logging so non-ASCII transcript text can never crash the pipeline.
Log output is diagnostic — it must never be the thing that takes down a job.
```

**13.4 — Generic debugging prompt ↻ reused constantly**

```
Here's the failure:

<paste the full traceback / actual output>

Expected: <what should have happened>
Actual:   <what happened>

Don't guess. Tell me the root cause first, show me the specific line, and only
then propose the fix. If you're not sure, tell me what to run to narrow it down.
```

**13.5 — Verify, don't assume**

```
You said that's fixed. Prove it — run the actual command and show me the real
output, not a description of what you expect the output to be.
```

*The single highest-value prompt in this file. AI assistants will confidently
report success without running anything. Making "show me the output" a habit
caught several bugs that would otherwise have shipped.*

---

## Phase 14 — What worked, and what didn't

### Prompt patterns that worked

| Pattern | Example | Why |
|---|---|---|
| **One module per prompt** | "Implement services/audio.py" | Scoped output I could actually review |
| **State inputs and outputs** | "Input: video path. Output: wav path or None" | Removes guesswork about the interface |
| **Name the error cases** | "Raise NetworkError for timeouts, not a generic Exception" | Error handling is the first thing skipped otherwise |
| **Ask for reasoning before code** | "Compare A and B, recommend one, name its weakness" | Produces a decision I can defend, not just code |
| **Demand proof** | "Run it and show me the real output" | Catches confidently-wrong "fixed it" claims |
| **Diagnose before fixing** | "Tell me the root cause first" | Stops plausible-looking patches over the wrong line |
| **Ask for tests with the code** | "Write test cases proving a partial match is rejected" | Forces the edge cases into the open |

### Prompt patterns that wasted time

| Anti-pattern | What went wrong |
|---|---|
| "Build the whole project" | Produced a large plausible skeleton that didn't run and was faster to rewrite than fix |
| "Fix the bug" (no traceback) | Guessed at a cause and patched an unrelated file |
| "Make it better" | Cosmetic refactoring, no behaviour change |
| "Add error handling" | Bare `except: pass` everywhere — worse than none |
| Accepting "done" without checking | Two bugs shipped that way and had to be found later |

### The three habits that mattered most

1. **Ask for the reasoning before the code.** A prompt that asks "which of
   these two, and what's the weakness of your pick?" produces a decision you
   can defend in an interview. A prompt that just asks for code produces code
   you have to defend without knowing why it's that way.

2. **Never accept "fixed" without output.** Always follow with *"run it and
   show me the actual result."*

3. **Put the constraint in the prompt, not the review.** Saying "store the path
   relative to the project root" up front is one line. Discovering it after
   the path leaked into an API response cost a debugging session.

---

## Appendix — A reusable prompt template

This is the shape most of the successful prompts above share:

```
Implement <file path>.

Purpose: <one sentence — its single responsibility>

Input:  <types and meaning>
Output: <types and meaning>

Requirements:
- <behaviour 1>
- <behaviour 2>
- <caching / performance constraint>

Error cases — raise a distinct exception for each:
- <case> -> <ExceptionName>
- <case> -> <ExceptionName>

Constraints:
- <what it must NOT do, e.g. must not import other services>
- <format constraints, e.g. paths relative not absolute>

Also write pytest tests covering: <the edge cases you care about>
```
