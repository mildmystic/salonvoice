import os

import pytest
from sqlalchemy import create_engine, text

from app.db import database_url


def _insert(db, table: str, **values) -> int:
    columns = ", ".join(values)
    params = ", ".join(f":{name}" for name in values)
    sql = f"INSERT INTO {table} ({columns}) VALUES ({params}) RETURNING id"
    return db.execute(text(sql), values).scalar_one()


@pytest.fixture
def db():
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("needs a database")
    engine = create_engine(database_url())
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()  # leave no test data behind
    engine.dispose()


@pytest.fixture
def ids(db) -> dict[str, int]:
    salon = _insert(db, "salons", name="Booking Test Salon")
    return {
        "salon_id": salon,
        "staff_id": _insert(db, "staff", salon_id=salon, name="Asha"),
        "service_id": _insert(
            db, "services", salon_id=salon, name="Haircut", duration_minutes=30, price_inr=300
        ),
        "customer_id": _insert(db, "customers", salon_id=salon, name="Ravi", phone="book-1"),
    }
