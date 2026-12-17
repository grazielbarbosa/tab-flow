from functools import lru_cache

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# SESSION_SECRET fraco é falha de subida, não aviso: a sessão assinada
# guarda o state do OAuth do Google. Placeholder conhecido, valor curto
# ou repetido não sobe — salvo exceção explícita de teste local
# (ALLOW_INSECURE_SESSION_SECRET=true), que nunca deve ir para produção.
_PLACEHOLDER_MARKERS = (
    "change-me",
    "changeme",
    "placeholder",
    "troque",
    "your-secret",
    "your_secret",
    "example-secret",
    "secret-here",
)
MIN_SESSION_SECRET_LENGTH = 32


class Settings(BaseSettings):
    database_url: str = "sqlite:///./storage/tabflow.db"
    redis_url: str = "redis://localhost:6379/0"
    storage_root: str = "./storage"
    google_client_secrets_file: str = "client_secret.json"
    google_credentials_file: str = "./storage/google_credentials.json"
    google_redirect_uri: str = "http://localhost:8000/api/auth/google/callback"
    # Sem padrão utilizável de propósito: quem não configurar
    # SESSION_SECRET não sobe (ver validador abaixo).
    session_secret: str = ""
    allow_insecure_session_secret: bool = False
    session_https_only: bool = False
    subprocess_timeout_seconds: int = 3600

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("session_secret", mode="before")
    @classmethod
    def _strip_session_secret(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _require_strong_session_secret(self) -> "Settings":
        if self.allow_insecure_session_secret:
            return self
        secret = self.session_secret
        lowered = secret.lower()
        if (
            len(secret) < MIN_SESSION_SECRET_LENGTH
            or any(marker in lowered for marker in _PLACEHOLDER_MARKERS)
            or len(set(secret)) < 8
        ):
            raise ValueError(
                "SESSION_SECRET ausente, placeholder ou curto demais: "
                f"defina um segredo aleatório com pelo menos "
                f"{MIN_SESSION_SECRET_LENGTH} caracteres "
                '(ex.: python -c "import secrets; '
                'print(secrets.token_urlsafe(32))"). '
                "ALLOW_INSECURE_SESSION_SECRET=true só para teste local."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
