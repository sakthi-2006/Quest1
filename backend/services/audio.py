import wave
from pathlib import Path

import av


TARGET_SAMPLE_RATE = 16000


def extract_audio(
    video_path: str,
    output_dir: str,
) -> str:
    """
    Decode the audio track into a 16 kHz mono PCM WAV file.

    Uses PyAV (bundled FFmpeg libraries) instead of shelling out to
    an `ffmpeg` executable, so the service works on any machine the
    Python dependencies install on.
    """

    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    audio_path = output / "audio.wav"

    container = av.open(video_path)

    try:

        audio_streams = [
            stream
            for stream in container.streams
            if stream.type == "audio"
        ]

        if not audio_streams:
            raise RuntimeError(
                f"No audio stream found in video: {video_path}"
            )

        resampler = av.AudioResampler(
            format="s16",
            layout="mono",
            rate=TARGET_SAMPLE_RATE,
        )

        with wave.open(str(audio_path), "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(TARGET_SAMPLE_RATE)

            for frame in container.decode(audio_streams[0]):

                resampled_frames = resampler.resample(frame)

                for resampled_frame in resampled_frames:
                    wav_file.writeframes(
                        resampled_frame.to_ndarray().tobytes()
                    )

    finally:
        container.close()

    return str(audio_path)
