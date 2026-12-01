"""Booking tables."""

from alembic import op

revision = "0001"
down_revision = None

ID = "id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY"
SALON = "salon_id BIGINT NOT NULL REFERENCES salons(id)"

STATEMENTS = [
    "CREATE EXTENSION IF NOT EXISTS btree_gist",
    f"CREATE TABLE salons ({ID}, name TEXT NOT NULL,"
    " timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata')",
    f"CREATE TABLE staff ({ID}, {SALON}, name TEXT NOT NULL, UNIQUE (salon_id, id))",
    f"CREATE TABLE services ({ID}, {SALON}, name TEXT NOT NULL,"
    " duration_minutes INT NOT NULL CHECK (duration_minutes > 0),"
    " price_inr INT NOT NULL CHECK (price_inr >= 0), UNIQUE (salon_id, id))",
    f"CREATE TABLE customers ({ID}, {SALON}, name TEXT NOT NULL, phone TEXT NOT NULL,"
    " UNIQUE (salon_id, id), UNIQUE (salon_id, phone))",
    f"""CREATE TABLE appointments (
        {ID}, {SALON},
        staff_id BIGINT NOT NULL,
        service_id BIGINT NOT NULL,
        customer_id BIGINT NOT NULL,
        start_at TIMESTAMPTZ NOT NULL,
        end_at TIMESTAMPTZ NOT NULL,
        status TEXT NOT NULL DEFAULT 'booked'
            CHECK (status IN ('booked', 'cancelled', 'completed', 'no_show')),
        CHECK (end_at > start_at),
        FOREIGN KEY (salon_id, staff_id) REFERENCES staff (salon_id, id),
        FOREIGN KEY (salon_id, service_id) REFERENCES services (salon_id, id),
        FOREIGN KEY (salon_id, customer_id) REFERENCES customers (salon_id, id),
        CONSTRAINT no_double_booking EXCLUDE USING gist
            (staff_id WITH =, tstzrange(start_at, end_at) WITH &&)
            WHERE (status <> 'cancelled')
    )""",
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for table in ("appointments", "customers", "services", "staff", "salons"):
        op.execute(f"DROP TABLE {table}")
