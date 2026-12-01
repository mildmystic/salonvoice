import os
from datetime import datetime

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.db import database_url

pytestmark = pytest.mark.skipif(os.getenv("RUN_DB_TESTS") != "1", reason="needs a database")


@pytest.fixture
def db():
    engine = create_engine(database_url())
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()  # leave no test data behind
    engine.dispose()


def insert(db, table: str, **values) -> int:
    columns = ", ".join(values)
    params = ", ".join(f":{name}" for name in values)
    sql = f"INSERT INTO {table} ({columns}) VALUES ({params}) RETURNING id"
    return db.execute(text(sql), values).scalar_one()


@pytest.fixture
def ids(db) -> dict[str, int]:
    salon = insert(db, "salons", name="Test Salon")
    return {
        "salon_id": salon,
        "staff_id": insert(db, "staff", salon_id=salon, name="Asha"),
        "service_id": insert(
            db, "services", salon_id=salon, name="Haircut", duration_minutes=30, price_inr=300
        ),
        "customer_id": insert(db, "customers", salon_id=salon, name="Ravi", phone="test-1"),
    }


def book(db, ids, start: str, end: str, status: str = "booked") -> int:
    return insert(
        db,
        "appointments",
        **ids,
        start_at=datetime.fromisoformat(f"2026-12-10T{start}+05:30"),
        end_at=datetime.fromisoformat(f"2026-12-10T{end}+05:30"),
        status=status,
    )


def test_overlap_is_rejected(db, ids) -> None:
    book(db, ids, "10:00", "10:30")

    with pytest.raises(IntegrityError, match="no_double_booking"):
        book(db, ids, "10:15", "10:45")


def test_back_to_back_is_allowed(db, ids) -> None:
    book(db, ids, "10:00", "10:30")

    assert book(db, ids, "10:30", "11:00")
