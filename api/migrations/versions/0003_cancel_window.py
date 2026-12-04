"""Salon ke liye cancellation window (kitne ghante pehle tak cancel ya reschedule ho sakta hai)."""

from alembic import op

revision = "0003"
down_revision = "0002"


# salons table mein naya column: default 2 ghante, negative nahi ho sakta.
def upgrade() -> None:
    op.execute(
        "ALTER TABLE salons ADD COLUMN cancel_window_hours INT NOT NULL DEFAULT 2"
        " CHECK (cancel_window_hours >= 0)"
    )


# Migration ko wapas undo karne ke liye column hata deta hai.
def downgrade() -> None:
    op.execute("ALTER TABLE salons DROP COLUMN cancel_window_hours")
