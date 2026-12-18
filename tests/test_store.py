from datetime import datetime, timezone

from agent.store import Store, older_than


def test_json_roundtrip_and_default(tmp_path):
    s = Store(tmp_path)
    assert s.read("missing.json", {"x": 1}) == {"x": 1}
    s.write("a.json", {"b": [1, 2]})
    assert s.read("a.json") == {"b": [1, 2]}
    assert not list(tmp_path.glob(".*.tmp")), "temp files must not be left behind"


def test_corrupt_json_returns_default(tmp_path):
    (tmp_path / "bad.json").write_text("{not json")
    assert Store(tmp_path).read("bad.json", "fallback") == "fallback"


def test_jsonl_skips_corrupt_lines(tmp_path):
    s = Store(tmp_path)
    s.append_line("archive/x.jsonl", {"a": 1})
    with open(tmp_path / "archive/x.jsonl", "a") as fh:
        fh.write("garbage\n")
    s.append_line("archive/x.jsonl", {"a": 2})
    assert [r["a"] for r in s.read_lines("archive/x.jsonl")] == [1, 2]


def test_retention_prunes_old_rows(tmp_path):
    s = Store(tmp_path)
    now = datetime(2026, 12, 18, tzinfo=timezone.utc)
    s.write_lines("archive/h.jsonl", [
        {"generated_at": "2025-11-01T00:00:00Z"},   # > 365 days old
        {"generated_at": "2026-06-01T00:00:00Z"},
        {"generated_at": None},
    ])
    removed = s.prune_lines("archive/h.jsonl", older_than(365, now))
    assert removed == 2 and len(s.read_lines("archive/h.jsonl")) == 1
