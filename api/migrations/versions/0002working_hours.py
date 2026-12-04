"""Working hours, breaks and days off per staff member."""

from alembic import op

revision = "0002"
down_revision = "0001"

ID = "id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY"
SALON = "salon_id BIGINT NOT NULL REFERENCES salons(id)"
STAFF = "staff_id BIGINT NOT NULL, FOREIGN KEY (salon_id, staff_id) REFERENCES staff (salon_id, id)"
WEEKDAY = "weekday INT NOT NULL CHECK (weekday BETWEEN 0 AND 6)"  # Monday is 0

STATEMENTS = [
    # No row for a weekday means the person does not work that day.
    f"CREATE TABLE staff_hours ({ID}, {SALON}, {WEEKDAY}, opens TIME NOT NULL,"
    f" closes TIME NOT NULL, CHECK (closes > opens), UNIQUE (staff_id, weekday), {STAFF})",
    f"CREATE TABLE staff_breaks ({ID}, {SALON}, {WEEKDAY}, starts TIME NOT NULL,"
    f" ends TIME NOT NULL, CHECK (ends > starts), {STAFF})",
    f"CREATE TABLE days_off ({ID}, {SALON}, day DATE NOT NULL, reason TEXT,"
    f" UNIQUE (staff_id, day), {STAFF})",
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


# Database mein 3 new tables create karta hai.


def downgrade() -> None:
    for table in ("days_off", "staff_breaks", "staff_hours"):
        op.execute(f"DROP TABLE {table}")


# Migration ko reverse karta hai. mtlb Agar working-hours migration rollback karni ho,
#  toh downgrade() ye 3 tables remove karega.
