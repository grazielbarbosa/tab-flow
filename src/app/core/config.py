from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./storage/tabflow.db"
    redis_url: str = "redis://localhost:6379/0"
    storage_root: str = "./storage"
    google_client_secrets_file: str = "client_secret.json"
    google_credentials_file: str = "./storage/google_credentials.json"
    google_redirect_uri: str = "http://localhost:8000/api/auth/google/callback"
    session_secret: str = "change-me-in-production"
    session_https_only: bool = False
    subprocess_timeout_seconds: int = 3600

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
