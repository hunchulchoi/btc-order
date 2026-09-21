from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://btc-order:btc-order@localhost:5432/btc-order"
    api_shared_secret: str = "dev-secret"
    # read-only dashboard secret; empty = fall back to api_shared_secret.
    # Set a different value in deployments so shared view links can't trade.
    dashboard_secret: str = ""
    # demo deployments are shared with clients — the dashboard is open to
    # everyone by default (bare URL works). Set DASHBOARD_PUBLIC=false to
    # re-lock it. Ignored in live mode (demo_trading=false).
    dashboard_public: bool = True

    @property
    def view_secret(self) -> str:
        return self.dashboard_secret or self.api_shared_secret

    @property
    def dashboard_is_public(self) -> bool:
        return self.demo_trading and self.dashboard_public

    @field_validator("database_url", mode="before")
    @classmethod
    def assemble_db_connection(cls, v: str) -> str:
        if isinstance(v, str):
            if v.startswith("postgresql://"):
                return "postgresql+psycopg://" + v[len("postgresql://"):]
            if v.startswith("postgres://"):
                return "postgresql+psycopg://" + v[len("postgres://"):]
        return v

    alert_channel: str = "none"  # none | telegram | email | all
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    mail_from: str = "btc-order@localhost"
    mail_to: str = ""

    okx_api_key: str = ""
    okx_api_secret: str = ""
    okx_passphrase: str = ""
    bitget_api_key: str = ""
    bitget_api_secret: str = ""
    bitget_passphrase: str = ""
    demo_trading: bool = True

    app_version: str = "0.1.0"

    snapshot_interval_sec: float = 60.0
    snapshot_inst_ids: str = "BTC-USDT"  # comma-separated

    @property
    def snapshot_inst_id_list(self) -> list[str]:
        return [s.strip() for s in self.snapshot_inst_ids.split(",") if s.strip()]


settings = Settings()
