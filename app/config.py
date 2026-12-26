from decimal import Decimal
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "wallet-withdrawal-api"
    environment: str = "production"
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/wallet_db"

    db_pool_size: int = 20
    db_max_overflow: int = 10
    db_pool_timeout_seconds: int = 10
    db_lock_timeout_ms: int = 5000
    db_statement_timeout_ms: int = 10000

    min_withdrawal_amount: Decimal = Decimal("1.00")
    max_single_withdrawal_amount: Decimal = Decimal("50000.00")


settings = Settings()
