import datetime as dt
from pathlib import Path

import pytest
from sqlalchemy import text

from backend.db import models
from backend.weekly.ingest import ingest_csv, load_window

SAMPLE = Path(__file__).resolve().parents[2] / "evals" / "data" / "reviews_sample.csv"
BASE = "content,score,at,appVersion,userName\nKYC is slow,2,2026-12-01 10:00:00,17.45.1,Asha Rao\n"


def rows(db):
    return db.query(models.Review).order_by(models.Review.id).all()


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_encodings_load(db, encoding):
    result = ingest_csv(db, BASE.encode(encoding))
    assert (result.stored, result.errors) == (1, [])
    [review] = rows(db)
    assert (review.safe_text, review.rating, review.date) == ("KYC is slow", 2, dt.date(2026, 12, 1))
    assert review.app_version == "17.45.1" and review.upload_id == result.upload_id


def test_play_console_column_names(db):
    data = (
        "Review Text,Star Rating,Review Submit Date and Time,App Version Name\n"
        "Cannot withdraw,1,2026-12-02T08:30:00Z,17.45.1\n,5,2026-12-02T08:31:00Z,17.45.1\n"
    )
    result = ingest_csv(db, data.encode("utf-16"))
    assert (result.stored, result.skipped, result.errors) == (1, 1, [])


def test_missing_column_stores_nothing(db):
    result = ingest_csv(db, b"content,at\nx,2026-12-01\n")
    assert result.stored == 0 and rows(db) == []
    assert any("rating" in error for error in result.errors)


def test_a_bad_row_rejects_the_whole_file(db):
    result = ingest_csv(db, BASE.encode() + b"bad,9,not a date,,\n")
    assert result.stored == 0 and rows(db) == []
    assert any("row 3" in error for error in result.errors)


def test_undecodable_file_is_rejected(db):
    result = ingest_csv(db, b"content,score,at\n\xff\xff\xff,1,2026-12-01\n")
    assert result.stored == 0 and result.errors


def test_reviewer_names_never_reach_the_database(db):
    ingest_csv(db, BASE.encode())
    stored = db.execute(text("SELECT t::text FROM reviews t")).scalars().all()
    assert not any("Asha" in row for row in stored)


def test_pii_is_redacted_and_marked(db):
    ingest_csv(db, b"content,score,at\nMy OTP is 482913,1,2026-12-01\n")
    [review] = rows(db)
    assert review.redacted and "482913" not in review.safe_text


def test_uploading_twice_stores_no_duplicates(db):
    ingest_csv(db, BASE.encode())
    again = ingest_csv(db, BASE.encode())
    assert (again.stored, again.skipped) == (0, 1) and len(rows(db)) == 1


def test_load_window(db):
    data = "content,score,at\nold,1,2026-11-01\nedge,1,2026-11-16\nnew,1,2026-12-13\nfuture,1,2026-12-20\n"
    ingest_csv(db, data.encode())
    assert [r.safe_text for r in load_window(db, dt.date(2026, 12, 13))] == ["edge", "new"]


def test_sample_file_loads(db):
    result = ingest_csv(db, SAMPLE.read_bytes())
    assert result.errors == [] and result.stored >= 60 and result.skipped >= 1
    assert sum(r.redacted for r in rows(db)) == 2
