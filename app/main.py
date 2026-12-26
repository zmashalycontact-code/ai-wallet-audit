import logging
import uuid
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import engine, get_db
from app.exceptions import register_exception_handlers
from app.schemas import ErrorResponse, WithdrawalCreateRequest, WithdrawalResponse
from app.services.withdrawal import create_withdrawal, get_withdrawal_by_id

logging.basicConfig(level=logging.WARNING)


@asynccontextmanager
async def lifespan(_: FastAPI):
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    yield
    await engine.dispose()


app = FastAPI(title="Wallet Withdrawal API", version="1.0.0", lifespan=lifespan)
register_exception_handlers(app)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    request.state.request_id = request_id
    response: Response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


async def get_current_user_id(
    x_user_id: Annotated[str | None, Header(alias="X-User-ID")] = None,
) -> uuid.UUID:
    if not x_user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing authentication credentials.")
    try:
        return uuid.UUID(x_user_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user identifier.") from exc


@app.get("/health/ready")
async def readiness_check(db: Annotated[AsyncSession, Depends(get_db)]):
    await db.execute(text("SELECT 1"))
    return {"status": "ready", "service": settings.app_name}


@app.post("/v1/wallets/{wallet_id}/withdrawals", response_model=WithdrawalResponse, status_code=status.HTTP_201_CREATED)
async def request_withdrawal(
    wallet_id: uuid.UUID,
    payload: WithdrawalCreateRequest,
    response: Response,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_\-]+$")],
    current_user_id: Annotated[uuid.UUID, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> WithdrawalResponse:
    result, replayed = await create_withdrawal(
        db,
        wallet_id=wallet_id,
        owner_id=current_user_id,
        idempotency_key=idempotency_key,
        payload=payload,
    )
    if replayed:
        response.status_code = status.HTTP_200_OK
        response.headers["Idempotent-Replayed"] = "true"
    return result


@app.get("/v1/withdrawals/{withdrawal_id}", response_model=WithdrawalResponse)
async def fetch_withdrawal(
    withdrawal_id: uuid.UUID,
    current_user_id: Annotated[uuid.UUID, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> WithdrawalResponse:
    return await get_withdrawal_by_id(db, withdrawal_id=withdrawal_id, owner_id=current_user_id)
