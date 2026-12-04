import os
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import URL, Connection, Engine, create_engine

load_dotenv(Path(__file__).resolve().parents[2] / ".env")


# .env ki values se database ka address banata hai.
# Docker ke andar host "postgres" hota hai, apne computer par 127.0.0.1.
def database_url() -> URL:
    return URL.create(
        "postgresql+psycopg",
        username=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "5433")),
        database=os.environ["POSTGRES_DB"],
    )


# Engine ek baar banta hai aur sab requests share karti hain (lru_cache ki wajah se).
# pool_pre_ping purane toot chuke connections ko pehle check karke hata deta hai.
@lru_cache
def get_engine() -> Engine:
    return create_engine(database_url(), pool_pre_ping=True)


# Har request ko apna connection aur apna transaction milta hai.
# Sab theek raha toh commit, koi bhi error aaya toh rollback (kuch save nahi hota).
def get_conn() -> Iterator[Connection]:
    with get_engine().begin() as connection:
        yield connection
