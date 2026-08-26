import os
from pathlib import Path

import yt_dlp
from yt_dlp.networking.impersonate import ImpersonateTarget


def _base_options(video_dir: Path) -> dict:

    return {
        "outtmpl": str(video_dir / "video.%(ext)s"),
        "retries": 5,
        "socket_timeout": 30,
        "noplaylist": True,
    }


def _resolve_path(ydl: "yt_dlp.YoutubeDL", info: dict) -> str:
    """
    Return the file yt-dlp actually wrote.

    prepare_filename() reports the *pre-merge* extension, so for any
    format that gets muxed (the common bestvideo+bestaudio case) it
    points at a file that does not exist. requested_downloads carries
    the real post-processing path, so prefer it.

    The returned value is normalized to a path relative to the current
    working directory when possible. yt-dlp sometimes returns absolute
    paths here; storing absolute Windows paths breaks the /outputs
    static URL mapping, so we keep everything relative to cwd.
    """

    def _relative(path_str: str) -> str:
        path = Path(path_str)
        try:
            return os.path.relpath(path)
        except ValueError:
            return path_str

    for download in info.get("requested_downloads") or []:

        path = download.get("filepath") or download.get("_filename")

        if path and Path(path).exists():
            return _relative(path)

    candidate = ydl.prepare_filename(info)

    if Path(candidate).exists():
        return _relative(candidate)

    # Last resort: whatever landed in the output directory.
    matches = sorted(Path(candidate).parent.glob("video.*"))

    if matches:
        return str(matches[0])

    raise RuntimeError(
        "yt-dlp reported success but no output file was found in "
        f"{Path(candidate).parent}."
    )


# Player clients tried in order. YouTube's newer signature/n-parameter
# challenges require a JS runtime (deno) that most machines don't have
# installed; without it yt-dlp silently falls back to whichever client
# needs no JS (often "visionos"), and that client frequently reports a
# perfectly public video as "not available". android/ios clients also
# skip the JS challenge but are far more permissive, so try those
# explicitly before letting yt-dlp choose on its own.
PLAYER_CLIENT_ATTEMPTS = (
    ["android", "web"],
    ["ios", "web"],
    None,  # yt-dlp's own default behaviour, as a last resort
)


def _is_retryable(exc: Exception) -> bool:

    message = str(exc).lower()

    return (
        "impersonate" in message
        or "curl_cffi" in message
        or "curl-cffi" in message
        or "not available" in message
        or "sign in" in message
        or "confirm you" in message
    )


def download_video(
    url: str,
    output_dir: str,
) -> str:

    video_dir = Path(output_dir)
    video_dir.mkdir(parents=True, exist_ok=True)

    base = _base_options(video_dir)

    attempts = []

    for clients in PLAYER_CLIENT_ATTEMPTS:

        options = dict(base)

        if clients is not None:
            options["extractor_args"] = {
                "youtube": {"player_client": clients},
            }

        # Impersonating Chrome gets past a lot of bot checks, but it
        # needs curl-cffi with a matching target compiled in. When
        # that support is missing yt-dlp raises before it ever tries
        # the network, so also try a plain request for each client
        # combination rather than failing the whole job.
        attempts.append(
            dict(options, impersonate=ImpersonateTarget.from_str("chrome"))
        )
        attempts.append(options)

    last_error: Exception | None = None

    for attempt in attempts:

        try:
            with yt_dlp.YoutubeDL(attempt) as ydl:
                info = ydl.extract_info(url, download=True)
                return _resolve_path(ydl, info)

        except Exception as exc:

            last_error = exc

            if not _is_retryable(exc):
                raise

    raise RuntimeError(
        f"Could not download {url}: {last_error}"
    ) from last_error
