import difflib
import re


FUZZY_MATCH_THRESHOLD = 0.75

# Try windows slightly shorter/longer than the target so that
# inserted or dropped words do not break the match.
WINDOW_SIZE_VARIATIONS = (-1, 0, 1)


def normalize_text(text: str) -> list[str]:
    """
    Convert text into normalized words for matching.
    """
    return re.findall(r"\b\w+\b", text.lower())


def _exact_match(
    target_words: list[str],
    words: list[dict],
    target_text: str,
) -> dict | None:
    """
    Find the first occurrence of the exact word sequence.
    """

    target_length = len(target_words)

    for i in range(
        len(words) - target_length + 1
    ):

        window = [
            item["word"]
            for item in words[
                i:i + target_length
            ]
        ]

        if window == target_words:

            matched_words = words[
                i:i + target_length
            ]

            return {
                "text": target_text,
                "start_time": matched_words[0]["start"],
                "end_time": matched_words[-1]["end"],
                "matched_words": matched_words,
                "score": 1.0,
            }

    return None


def _fuzzy_match(
    target_words: list[str],
    words: list[dict],
) -> dict | None:
    """
    Sliding-window similarity search used as a fallback when the
    exact word sequence cannot be found (e.g. small speech
    recognition errors). Returns the best scoring window whose
    similarity ratio reaches FUZZY_MATCH_THRESHOLD, otherwise None.
    """

    best = None

    for size_variation in WINDOW_SIZE_VARIATIONS:

        length = len(target_words) + size_variation

        if length <= 0:
            continue

        for i in range(
            len(words) - length + 1
        ):

            window = [
                item["word"]
                for item in words[i:i + length]
            ]

            score = difflib.SequenceMatcher(
                None,
                window,
                target_words,
            ).ratio()

            if best is None or score > best["score"]:

                best = {
                    "score": score,
                    "matched_words": words[
                        i:i + length
                    ],
                }

    if best is None or best["score"] < FUZZY_MATCH_THRESHOLD:
        return None

    matched_words = best["matched_words"]

    return {
        "text": " ".join(
            item["word"]
            for item in matched_words
        ),
        "start_time": matched_words[0]["start"],
        "end_time": matched_words[-1]["end"],
        "matched_words": matched_words,
        "score": round(best["score"], 3),
    }


def find_timeline(
    target_text: str,
    transcript: list[dict],
) -> dict | None:

    target_words = normalize_text(target_text)

    if not target_words:
        return None

    normalized_transcript = []

    for item in transcript:
        words = normalize_text(item["word"])

        if words:
            normalized_transcript.append(
                {
                    "word": words[0],
                    "start": item["start"],
                    "end": item["end"],
                }
            )

    exact = _exact_match(
        target_words,
        normalized_transcript,
        target_text,
    )

    if exact is not None:
        return exact

    return _fuzzy_match(
        target_words,
        normalized_transcript,
    )
