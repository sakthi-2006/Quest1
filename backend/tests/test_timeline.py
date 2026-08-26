"""
Quick validation of the dialogue matching logic.
Run: uv run python _test_timeline.py
"""

from services.timeline import find_timeline

transcript = [
    {"word": "hello", "start": 1.0, "end": 1.5},
    {"word": "there", "start": 1.6, "end": 2.0},
    {"word": "my", "start": 2.5, "end": 2.7},
    {"word": "mind", "start": 2.8, "end": 3.1},
    {"word": "rebels", "start": 3.2, "end": 3.7},
    {"word": "at", "start": 3.8, "end": 3.9},
    {"word": "stagnation.", "start": 4.0, "end": 4.6},
    {"word": "goodbye", "start": 5.0, "end": 5.5},
]

# 1. Exact match (with punctuation/case differences)
r = find_timeline("My mind rebels at stagnation", transcript)
assert r is not None and r["score"] == 1.0, f"exact match failed: {r}"
assert abs(r["start_time"] - 2.5) < 1e-9
assert abs(r["end_time"] - 4.6) < 1e-9
print("PASS exact:", r["text"], "->", r["start_time"], "-", r["end_time"])

# 2. Fuzzy match (one word misrecognized: 'stagnation' -> 'stagnations')
noisy = [dict(w) for w in transcript]
noisy[6]["word"] = "stagnations"
r = find_timeline("My mind rebels at stagnation", noisy)
assert r is not None and 0.75 <= r["score"] < 1.0, f"fuzzy failed: {r}"
print("PASS fuzzy:", r["text"], "score", r["score"])

# 3. Fuzzy with dropped word ('at' missing)
noisy = [w for w in transcript if w["word"] != "at"]
r = find_timeline("My mind rebels at stagnation", noisy)
assert r is not None, "fuzzy-with-drop failed"
print("PASS fuzzy-drop:", r["text"], "score", r["score"])

# 4. No match at all
r = find_timeline("completely different sentence here", transcript)
assert r is None
print("PASS no-match returns None")

print("ALL TIMELINE TESTS PASSED")
