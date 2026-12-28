import asyncio
import os
import subprocess

from dotenv import load_dotenv

from src.trading.broker import reset_broker

from .seed import seed

load_dotenv()


async def reset():
    DATABASE_PROVIDER = os.getenv("DATABASE_PROVIDER", "sqlite")

    if DATABASE_PROVIDER == "supabase":
        subprocess.run(["supabase", "db", "reset"], check=True)
    else:
        if os.path.exists("database.db"):
            os.remove("database.db")

    reset_broker()

    print("database reset")

    await seed()


def main():
    asyncio.run(reset())
