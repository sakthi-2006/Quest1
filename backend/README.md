# Quest1 — Video Dialogue Finder Backend

FastAPI service that, given a media URL and a dialogue line, finds the exact
video frame where that line appears: its `HH:MM:SS.sss` timestamp, frame number,
the extracted text and the frame image.

- Design & approach: [`docs/DESIGN.md`](docs/DESIGN.md)
- Interactive API docs: <http://127.0.0.1:8000/docs> once running

## Quick start

```bash
cd backend
cp .env.example .env      # fill in your PostgreSQL credentials (Neon works)
uv sync
uv run alembic upgrade head
uv run uvicorn main:app --reload
```

## One-shot solve

```bash
curl -X POST http://127.0.0.1:8000/solve \
  -H "Content-Type: application/json" \
  -d '{"url": "https://ok.ru/video/248244667877", "query": "My mind rebels at stagnation"}'
```

