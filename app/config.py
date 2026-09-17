from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://btc-order:btc-order@localhost:5432/btc-order"
    api_shared_secret: str = "dev-secret"


settings = Settings()
