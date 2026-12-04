# Is file ka kaam: Tests ke liye common setup aur reusable data provide karna.
# Isse har test mein baar-baar database connection aur sample salon,
#  staff, service create nahi karna padta.

import os
from datetime import time

import pytest
from sqlalchemy import create_engine, text

from app.db import database_url


# Database mein ek new row insert karta hai aur salon ki ID return karta hai.
def _insert(db, table: str, **values) -> int:
    columns = ", ".join(values)
    params = ", ".join(f":{name}" for name in values)
    sql = f"INSERT INTO {table} ({columns}) VALUES ({params}) RETURNING id"
    return db.execute(text(sql), values).scalar_one()


@pytest.fixture
def db():  # Database connection provide karta hai.
    if os.getenv("RUN_DB_TESTS") != "1":  # Check hota hai ki RUN_DB_TESTS=1 hai ya nahi.
        pytest.skip("needs a database")
    engine = create_engine(database_url())  # Database engine create hota hai.
    with engine.connect() as connection:  # Database connection open hota hai.
        transaction = connection.begin()
        yield connection
        transaction.rollback()  # leave no test data behind means test complete
        # hone ke baad transaction rollback hota hai.
    engine.dispose()  # Database engine dispose hota hai.


# Test ke dauraan jo temporary data insert hua tha,
# woh permanently database mein save nahi rahega.


@pytest.fixture
def ids(
    db,
) -> dict[str, int]:  # Test ke liye sample salon, staff, service aur customer create karta hai.
    salon = _insert(db, "salons", name="Booking Test Salon")
    staff = _insert(db, "staff", salon_id=salon, name="Asha")
    for weekday in range(7):  # open every day, 10:00 to 20:00, like the old default
        _insert(
            db,
            "staff_hours",  # In sabki IDs ek dictionary mein return hoti hain.
            salon_id=salon,  # Isliye test mein baar-baar IDs create karne ki zarurat nahi hoti.
            staff_id=staff,
            weekday=weekday,
            opens=time(10, 0),
            closes=time(20, 0),
        )
    return {
        "salon_id": salon,
        "staff_id": staff,
        "service_id": _insert(
            db, "services", salon_id=salon, name="Haircut", duration_minutes=30, price_inr=300
        ),
        "customer_id": _insert(db, "customers", salon_id=salon, name="Ravi", phone="book-1"),
    }
