"""
Standalone download check.

Run from the backend directory:

    python tests/test_downloader.py "<video url>"

It exercises only the yt-dlp step, so a failure here rules the rest of
the pipeline (audio, Whisper, OpenCV, Postgres) out of the picture.
"""

import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.downloader import download_video  # noqa: E402


DEFAULT_URL = "https://youtu.be/dPTKl5H5ftg?si=w8tnZ4JeEJAGOJyw"


def main() -> int:

    url = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL

    print(f"Downloading: {url}")

    try:
        path = download_video(url, output_dir="outputs/_download_check")
    except Exception as exc:
        print(f"\nFAILED: {type(exc).__name__}: {exc}\n")
        traceback.print_exc()
        return 1

    size = Path(path).stat().st_size

    print(f"\nOK: {path} ({size / 1_000_000:.1f} MB)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
