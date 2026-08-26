import os
import threading
import uuid
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from db.database import SessionLocal
from db.models import Video
from db.repository import (
    create_video,
    get_match_by_query,
    get_matches_for_video,
    get_video_by_id,
    get_video_by_url,
    update_video,
)
from services.dialogue import find_dialogue
from services.pipeline import process_video

load_dotenv()

app = FastAPI(
    title="Quest - Video Dialogue Finder",
    description=(
        "Given a media URL and a dialogue line, find the exact video "
        "frame where that dialogue appears, its timestamp, frame "
        "number and the corresponding frame image."
    ),
    version="0.1.0",
)

# ----------------------------------------------------------------
# Serve downloaded videos / extracted frames as static files.
# Frame image paths stored in the DB are relative ("outputs/<id>/...")
# so they map directly to URLs under /outputs.
# ----------------------------------------------------------------

OUTPUTS_DIR = Path("outputs")
OUTPUTS_DIR.mkdir(exist_ok=True)

app.mount(
    "/outputs",
    StaticFiles(directory=str(OUTPUTS_DIR)),
    name="outputs",
)


# ----------------------------------------------------------------
# Background processing state.
# Downloading + transcribing can take minutes, so processing runs in
# a daemon thread and clients poll GET /videos/{video_id}.
# ----------------------------------------------------------------

_processing_lock = threading.Lock()
_processing: set[str] = set()


def _run_pipeline(url: str, video_id: str) -> None:

    try:
        process_video(url)
    except Exception as exc:
        # pipeline already flags status="failed" on the video row.
        # Encode ASCII-safe so non-ASCII (e.g. Hindi) transcript text in
        # error messages can never crash the logger itself.
        line = f"Pipeline failed for {url}: {type(exc).__name__}: {exc}"
        try:
            print(line)
        except UnicodeEncodeError:
            print(line.encode("ascii", "replace").decode("ascii"))
    finally:
        with _processing_lock:
            _processing.discard(video_id)


def _start_processing(url: str, video_id: str) -> bool:
    """
    Start the pipeline thread unless it is already running for this
    video. Returns True if a new thread was started.
    """

    with _processing_lock:

        if video_id in _processing:
            return False

        _processing.add(video_id)

    thread = threading.Thread(
        target=_run_pipeline,
        args=(url, video_id),
        daemon=True,
    )

    thread.start()

    return True


# ----------------------------------------------------------------
# Request models
# ----------------------------------------------------------------


class VideoRequest(BaseModel):
    url: str


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    video_id: str | None = None
    url: str | None = None


class SolveRequest(BaseModel):
    url: str
    query: str = Field(min_length=1)


# ----------------------------------------------------------------
# Serialization / formatting helpers
# ----------------------------------------------------------------


def format_timestamp(seconds: float) -> str:
    """
    Render seconds as HH:MM:SS.sss (the output format required by
    the problem statement).
    """
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60

    return f"{hours:02d}:{minutes:02d}:{secs:06.3f}"


def serialize_video(video: Video) -> dict:

    return {
        "video_id": str(video.id),
        "url": video.url,
        "status": video.status,
        "duration": video.duration,
        "fps": video.fps,
        "frame_count": video.frame_count,
        "width": video.width,
        "height": video.height,
        "error": video.error,
        "created_at": str(video.created_at),
    }


def _output_url(path_like) -> str:
    """
    Convert a stored frame path into a URL served under /outputs.

    Handles both relative ("outputs\\<id>\\frames\\frame_N.jpg") and
    absolute ("C:\\...\\outputs\\<id>\\...") values defensively.
    """
    text = str(path_like).replace("\\", "/")

    # If absolute (contains a drive letter), keep only the /outputs part.
    idx = text.lower().find("outputs")
    if idx >= 0:
        text = text[idx:]

    if not text.startswith("outputs"):
        text = "outputs/" + text.lstrip("/")

    return "/" + text


def serialize_match(match) -> dict:

    return {
        "match_id": str(match.id),
        "query": match.query_text,
        "matched_text": match.matched_text,
        "timestamp": format_timestamp(match.frame_timestamp),
        "timestamp_seconds": round(match.frame_timestamp, 3),
        "start_time_seconds": round(match.start_time, 3),
        "end_time_seconds": round(match.end_time, 3),
        "frame_number": match.frame_number,
        "image_url": _output_url(match.frame_path),
    }


def parse_video_id(video_id: str) -> uuid.UUID:

    try:
        return uuid.UUID(video_id)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"'{video_id}' is not a valid video id (expected UUID).",
        )


@app.get("/")
def root():

    return {
        "message": "quest video dialogue finder",
        "docs": "/docs",
        "endpoints": {
            "POST /videos": "register a URL and start processing (async)",
            "GET /videos/{video_id}": "processing status + metadata",
            "POST /search": "find dialogue in an already processed video",
            "POST /solve": "one-shot synchronous URL+dialogue -> frame result",
        },
        "frontend": "/app",
    }


@app.get("/app", include_in_schema=False)
def frontend():
    return FileResponse("static/index.html")



# ----------------------------------------------------------------
# Endpoints: async processing
# ----------------------------------------------------------------


@app.post("/videos")
def submit_video(request: VideoRequest):

    with SessionLocal() as session:

        video = get_video_by_url(session, request.url)

        if video is None:
            video = create_video(session, request.url)
        elif video.status == "failed":
            # Reset synchronously, before returning, so the frontend's
            # first poll can never observe the previous run's terminal
            # "failed" status and mistake it for this run's outcome.
            video = update_video(session, video, status="pending", error=None)

        video_id = str(video.id)
        status = video.status

    started = _start_processing(request.url, video_id)

    return {
        "video_id": video_id,
        "status": status,
        "processing_started": started,
        "poll": f"/videos/{video_id}",
    }


@app.get("/videos/{video_id}")
def get_video(video_id: str):

    with SessionLocal() as session:

        video = get_video_by_id(session, parse_video_id(video_id))

        if video is None:
            raise HTTPException(
                status_code=404,
                detail=f"Video not found: {video_id}",
            )

        matches = [
            serialize_match(match)
            for match in get_matches_for_video(session, video.id)
        ]

        result = serialize_video(video)
        result["matches"] = matches

        return result


# ----------------------------------------------------------------
# Endpoints: dialogue search
# ----------------------------------------------------------------


def _resolve_video(session, video_id: str | None, url: str | None) -> Video:

    if video_id is None and url is None:
        raise HTTPException(
            status_code=422,
            detail="Provide either 'video_id' or 'url'.",
        )

    if video_id is not None:
        video = get_video_by_id(session, parse_video_id(video_id))
    else:
        video = get_video_by_url(session, url)

    if video is None:
        raise HTTPException(
            status_code=404,
            detail="Video not found. Submit it first via POST /videos.",
        )

    return video


def _run_search(session, video: Video, query: str) -> dict:

    # 1. Return the cached match when the same query ran before.
    existing = get_match_by_query(session, video.id, query)

    if existing is not None:
        result = serialize_match(existing)
        result["cached"] = True
        return result

    # 2. Otherwise locate the timeline and extract the frame.
    try:
        found = find_dialogue(video.id, query)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    if found is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"Dialogue not found in transcript: '{query}'. The line "
                "may be absent from this video, or too different from "
                "the transcribed speech."
            ),
        )

    match = get_match_by_query(session, video.id, query)

    result = serialize_match(match) if match is not None else {
        "match_id": found["match_id"],
        "matched_text": found["text"],
        "timestamp": format_timestamp(found["frame_timestamp"]),
        "timestamp_seconds": round(found["frame_timestamp"], 3),
        "start_time_seconds": round(found["start_time"], 3),
        "end_time_seconds": round(found["end_time"], 3),
        "frame_number": found["frame_number"],
        "image_url": _output_url(found["frame_path"]),
    }

    result["cached"] = False

    return result


@app.post("/search")
def search_dialogue(request: SearchRequest):

    with SessionLocal() as session:

        video = _resolve_video(
            session,
            request.video_id,
            request.url,
        )

        return _run_search(session, video, request.query)


@app.post("/solve")
def solve(request: SolveRequest):
    """
    One-shot endpoint implementing the problem statement contract.

    Input : media URL + target dialogue
    Output: timestamp (HH:MM:SS.sss), frame number, dialogue text and
            a link to the corresponding frame image.

    Blocks until processing finishes; for long videos prefer
    POST /videos followed by GET /videos/{id}, then POST /search.
    """

    with SessionLocal() as session:

        video = get_video_by_url(session, request.url)

        if video is None:
            video = create_video(session, request.url)

        video_id = str(video.id)
        status = video.status

    if video_id in _processing:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Video is currently being processed.",
                "video_id": video_id,
                "status": status,
                "poll": f"/videos/{video_id}",
            },
        )

    try:
        process_video(request.url)
    except Exception as exc:

        with SessionLocal() as session:
            failed = get_video_by_id(session, uuid.UUID(video_id))
            reason = failed.error if failed is not None else None

        raise HTTPException(
            status_code=502,
            detail={
                "message": "Failed to process video.",
                "reason": reason or f"{type(exc).__name__}: {exc}",
                "video_id": video_id,
            },
        )

    with SessionLocal() as session:

        video = get_video_by_id(session, uuid.UUID(video_id))

        result = _run_search(session, video, request.query)

    result["video_id"] = video_id
    result["url"] = request.url

    return result



