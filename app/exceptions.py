import logging
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, OperationalError

logger = logging.getLogger(__name__)


class AppError(Exception):
    status_code: int = status.HTTP_400_BAD_REQUEST
    error_type: str = "app_error"
    title: str = "Application Error"

    def __init__(self, detail: str):
        self.detail = detail
        super().__init__(detail)


class WalletNotFoundError(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    error_type = "wallet_not_found"
    title = "Wallet Not Found"


class WalletAccessDeniedError(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    error_type = "wallet_access_denied"
    title = "Wallet Access Denied"


class WalletNotActiveError(AppError):
    status_code = status.HTTP_409_CONFLICT
    error_type = "wallet_not_active"
    title = "Wallet Not Active"


class CurrencyMismatchError(AppError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    error_type = "currency_mismatch"
    title = "Currency Mismatch"


class InsufficientFundsError(AppError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    error_type = "insufficient_funds"
    title = "Insufficient Funds"


class DailyLimitExceededError(AppError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    error_type = "daily_limit_exceeded"
    title = "Daily Withdrawal Limit Exceeded"


class IdempotencyConflictError(AppError):
    status_code = status.HTTP_409_CONFLICT
    error_type = "idempotency_conflict"
    title = "Idempotency Key Conflict"


class IdempotencyInProgressError(AppError):
    status_code = status.HTTP_409_CONFLICT
    error_type = "idempotency_in_progress"
    title = "Request Already In Progress"


class WithdrawalNotFoundError(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    error_type = "withdrawal_not_found"
    title = "Withdrawal Not Found"


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _extract_pg_sqlstate(exc: DBAPIError) -> str | None:
    orig = getattr(exc, "orig", None)
    return getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "type": exc.error_type,
                "title": exc.title,
                "status": exc.status_code,
                "detail": exc.detail,
                "request_id": _request_id(request),
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        field_errors = [
            {
                "field": ".".join(str(loc) for loc in err["loc"] if loc != "body"),
                "message": err["msg"],
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "type": "validation_error",
                "title": "Request Validation Failed",
                "status": status.HTTP_422_UNPROCESSABLE_ENTITY,
                "detail": "One or more request fields failed validation.",
                "request_id": _request_id(request),
                "errors": field_errors,
            },
        )

    @app.exception_handler(OperationalError)
    @app.exception_handler(DBAPIError)
    async def db_error_handler(request: Request, exc: DBAPIError) -> JSONResponse:
        sqlstate = _extract_pg_sqlstate(exc)
        logger.exception("Database error (sqlstate=%s, request_id=%s)", sqlstate, _request_id(request))
        if sqlstate in {"55P03", "40P01", "40001"}:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                headers={"Retry-After": "1"},
                content={
                    "type": "transient_database_contention",
                    "title": "Temporary Contention",
                    "status": status.HTTP_503_SERVICE_UNAVAILABLE,
                    "detail": "Wallet is busy processing another transaction.",
                    "request_id": _request_id(request),
                },
            )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "type": "database_unavailable",
                "title": "Service Temporarily Unavailable",
                "status": status.HTTP_503_SERVICE_UNAVAILABLE,
                "detail": "A database error occurred while processing your request.",
                "request_id": _request_id(request),
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error (request_id=%s)", _request_id(request))
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "type": "internal_server_error",
                "title": "Internal Server Error",
                "status": status.HTTP_500_INTERNAL_SERVER_ERROR,
                "detail": "An unexpected error occurred.",
                "request_id": _request_id(request),
            },
        )
