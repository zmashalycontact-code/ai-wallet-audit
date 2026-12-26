import asyncio
from app.database import Base, engine
import app.models  # noqa: F401

async def main():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()
    print("Database schema ready.")

asyncio.run(main())
