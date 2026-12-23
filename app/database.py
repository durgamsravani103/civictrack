import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker


PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def get_database_url():
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        return f"sqlite:///{PROJECT_ROOT / 'civictrack.db'}"
    if database_url.startswith("postgres://"):
        return database_url.replace("postgres://", "postgresql://", 1)
    return database_url


database_url = get_database_url()
connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}

engine = create_engine(database_url, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def migrate_database(database_engine=engine):
    if "issues" not in inspect(database_engine).get_table_names():
        return

    columns = {column["name"] for column in inspect(database_engine).get_columns("issues")}
    with database_engine.begin() as connection:
        if "description_en" not in columns:
            connection.execute(
                text("ALTER TABLE issues ADD COLUMN description_en TEXT NOT NULL DEFAULT ''")
            )
        if "ai_reason" not in columns:
            connection.execute(
                text("ALTER TABLE issues ADD COLUMN ai_reason TEXT NOT NULL DEFAULT ''")
            )
        if "upvotes" not in columns:
            connection.execute(
                text("ALTER TABLE issues ADD COLUMN upvotes INTEGER NOT NULL DEFAULT 0")
            )

        connection.execute(
            text("UPDATE issues SET description_en = description WHERE description_en = ''")
        )
        connection.execute(text("UPDATE issues SET category = 'Road' WHERE category = 'Roads'"))
        connection.execute(
            text("UPDATE issues SET category = 'Electricity' WHERE category = 'Lighting'")
        )
        connection.execute(text("UPDATE issues SET category = 'Other' WHERE category = 'Parks'"))
        connection.execute(text("UPDATE issues SET priority = 'High' WHERE priority = 'Urgent'"))
