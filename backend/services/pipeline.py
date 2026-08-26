import traceback
from pathlib import Path

from db.database import SessionLocal
from db.repository import (
    create_transcript_words,
    create_video,
    get_video_by_url,
    has_transcript,
    update_video,
)
from services.audio import extract_audio
from services.downloader import download_video
from services.frame import get_video_metadata
from services.transcription import transcribe_audio


def _log(text: str) -> None:
    """
    Print without ever crashing on a console that cannot encode the
    text (Windows cp1252 vs. non-ASCII transcript/error content).
    Also appended to a log file so failures can be inspected without
    needing the live server console.
    """
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode("ascii", "replace").decode("ascii"))

    try:
        with open("pipeline_errors.log", "a", encoding="utf-8") as f:
            f.write(text)
            if not text.endswith("\n"):
                f.write("\n")
            f.write("-" * 70 + "\n")
    except Exception:
        pass


def process_video(url: str) -> dict:

    with SessionLocal() as session:

        # 1. Find existing video
        video = get_video_by_url(session, url)

        # 2. Create record if this URL is new
        if video is None:
            video = create_video(session, url)

        # Close any read-only transaction before long-running work below.
        # Neon terminates connections that stay "idle in transaction" for
        # too long (its free-tier default is ~30s), which silently kills
        # the session mid-pipeline. Committing here releases it.
        session.commit()

        # A new run supersedes whatever went wrong last time.
        if video.error is not None:
            video = update_video(session, video, error=None)

        try:

            output_dir = Path("outputs") / str(video.id)

            # --------------------------------
            # 3. Download video if necessary
            # --------------------------------

            if not video.file_path:

                video = update_video(
                    session,
                    video,
                    status="downloading",
                )

                _log(f"[{video.id}] stage=downloading url={url}")

                video_path = download_video(
                    url,
                    output_dir=str(output_dir),
                )

                metadata = get_video_metadata(video_path)

                video = update_video(
                    session,
                    video,
                    status="video_ready",
                    file_path=video_path,
                    fps=metadata["fps"],
                    duration=metadata["duration"],
                    frame_count=metadata["frame_count"],
                    width=metadata["width"],
                    height=metadata["height"],
                )

            # --------------------------------
            # 4. Extract audio if necessary
            # --------------------------------

            if not video.audio_path:

                video = update_video(
                    session,
                    video,
                    status="extracting_audio",
                )

                _log(f"[{video.id}] stage=extracting_audio path={video.file_path}")

                audio_path = extract_audio(
                    video.file_path,
                    output_dir=str(output_dir),
                )

                video = update_video(
                    session,
                    video,
                    status="audio_ready",
                    audio_path=audio_path,
                )

            # --------------------------------
            # 5. Transcribe if necessary
            # --------------------------------

            if not has_transcript(session, video.id):

                # The SELECT above opened a transaction; close it before the
                # multi-minute transcription so the connection stays fresh.
                session.commit()

                video = update_video(
                    session,
                    video,
                    status="transcribing",
                )

                _log(f"[{video.id}] stage=transcribing path={video.audio_path}")

                words = transcribe_audio(
                    video.audio_path,
                )

                create_transcript_words(
                    session,
                    video.id,
                    words,
                )

                video = update_video(
                    session,
                    video,
                    status="transcribed",
                )

            # --------------------------------
            # 6. Return result
            # --------------------------------

            return {
                "video_id": str(video.id),
                "url": video.url,
                "status": video.status,
                "file_path": video.file_path,
                "audio_path": video.audio_path,
            }

        except Exception as exc:

            # Persist the reason so GET /videos/{id} (and the UI) can
            # show something better than "processing failed".
            reason = f"{type(exc).__name__}: {exc}".strip()

            _log(f"[{getattr(video, 'id', '?')}] FAILED at stage={video.status!r}: {reason}")
            _log(traceback.format_exc())

            try:
                session.rollback()
                update_video(
                    session,
                    video,
                    status="failed",
                    error=reason[:1000],
                )
            except Exception:
                # Never let bookkeeping mask the original failure.
                _log(traceback.format_exc())

            raise
