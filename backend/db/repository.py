from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import DialogueMatch, TranscriptWord, Video


def get_video_by_url(
    session: Session,
    url: str,
) -> Video | None:
    statement = select(Video).where(Video.url == url)

    return session.scalar(statement)


def create_video(
    session: Session,
    url: str,
) -> Video:
    video = Video(
        url=url,
        status="pending",
    )

    session.add(video)
    session.commit()
    session.refresh(video)

    return video


def update_video(
    session: Session,
    video: Video,
    **fields,
) -> Video:
    for field, value in fields.items():
        setattr(video, field, value)

    session.commit()
    session.refresh(video)

    return video


def create_transcript_words(
    session: Session,
    video_id,
    words: list[dict],
) -> None:
    """
    Persist transcript words in small batches, committing each batch.

    Keeping writes small and short-lived avoids leaving a large,
    idle-in-transaction connection open on Neon, which terminates
    connections that sit too long without queries.
    """

    BATCH_SIZE = 400

    for i in range(0, len(words), BATCH_SIZE):

        batch = words[i:i + BATCH_SIZE]

        transcript_words = [
            TranscriptWord(
                video_id=video_id,
                word=item["word"],
                start_time=item["start"],
                end_time=item["end"],
            )
            for item in batch
        ]

        session.add_all(transcript_words)
        session.commit()


def has_transcript(
    session: Session,
    video_id,
) -> bool:
    statement = (
        select(TranscriptWord.id)
        .where(TranscriptWord.video_id == video_id)
        .limit(1)
    )

    return session.scalar(statement) is not None


def get_transcript(
    session: Session,
    video_id,
) -> list[dict]:

    statement = (
        select(TranscriptWord)
        .where(TranscriptWord.video_id == video_id)
        .order_by(TranscriptWord.start_time)
    )

    words = session.scalars(statement).all()

    return [
        {
            "word": word.word,
            "start": word.start_time,
            "end": word.end_time,
        }
        for word in words
    ]


def create_dialogue_match(
    session: Session,
    video_id,
    query_text: str,
    timeline: dict,
    frame: dict,
) -> DialogueMatch:

    match = DialogueMatch(
        video_id=video_id,
        query_text=query_text,
        matched_text=timeline["text"],
        start_time=timeline["start_time"],
        end_time=timeline["end_time"],
        frame_number=frame["frame_number"],
        frame_timestamp=frame["timestamp"],
        frame_path=frame["image_path"],
    )

    session.add(match)
    session.commit()
    session.refresh(match)

    return match


def get_video_by_id(
    session: Session,
    video_id,
) -> Video | None:
    return session.get(Video, video_id)


def get_matches_for_video(
    session: Session,
    video_id,
) -> list[DialogueMatch]:

    statement = (
        select(DialogueMatch)
        .where(DialogueMatch.video_id == video_id)
        .order_by(DialogueMatch.created_at)
    )

    return list(session.scalars(statement).all())


def get_match_by_query(
    session: Session,
    video_id,
    query_text: str,
) -> DialogueMatch | None:

    statement = (
        select(DialogueMatch)
        .where(
            DialogueMatch.video_id == video_id,
            DialogueMatch.query_text == query_text,
        )
        .limit(1)
    )

    return session.scalar(statement)
