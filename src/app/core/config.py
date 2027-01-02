import re
from functools import lru_cache

from pydantic import Field, field_validator, model_validator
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
    # Rate limiting/cotas (issue #65): tetos por IP numa janela deslizante
    # e cota de músicas ativas/pendentes. Valores de uso pessoal; subir
    # via env se o uso legítimo esbarrar neles. Todos positivos — zero ou
    # negativo é erro de configuração e recusa a subida.
    rate_limit_window_seconds: int = Field(default=60, gt=0)
    rate_limit_mutating_per_window: int = Field(default=60, gt=0)
    rate_limit_expensive_per_window: int = Field(default=10, gt=0)
    max_active_jobs: int = Field(default=20, gt=0)
    # Tetos do yt-dlp (#65): vídeo de horas não consome disco/CPU do
    # worker. 30 min cobre música de louvor com folga; 500 MB é teto do
    # arquivo baixado antes da extração do áudio.
    max_video_duration_seconds: int = Field(default=1800, gt=0)
    max_video_filesize_mb: int = Field(default=500, gt=0)
    # Controle de acesso na origem (issue #64): TrustedHost e CSRF
    # sempre ativos; JWT do Cloudflare Access quando configurado.
    # TRUSTED_HOSTS é lista separada por vírgula — no deploy atrás do
    # Tunnel, incluir o hostname público; host fora da lista é 400.
    trusted_hosts: str = "localhost,127.0.0.1"
    # Origens extras aceitas no CSRF (lista por vírgula, ex.:
    # https://tabflow.exemplo.com); a própria origem sempre vale.
    allowed_origins: str = ""
    # /docs, /redoc e /openapi.json desligados por padrão (#64): ligar
    # só localmente ou atrás do Access, nunca expostos sem auth.
    docs_enabled: bool = False
    # Cloudflare Access (caminho B da #75): team domain sem esquema
    # (ex.: "minhaequipe" ou "minhaequipe.cloudflareaccess.com") e o
    # AUD da aplicação Access. Os dois juntos ligam a validação do JWT
    # na origem em toda rota; um só é erro de configuração.
    cf_access_team_domain: str = ""
    cf_access_aud: str = ""
    # Allowlist opcional de e-mails do Access (lista por vírgula).
    cf_access_allowed_emails: str = ""
    # Trava de deploy: true exige team+AUD configurados, senão não sobe.
    require_access_auth: bool = False

    @property
    def trusted_host_list(self) -> tuple[str, ...]:
        return tuple(
            host.strip().lower()
            for host in self.trusted_hosts.split(",")
            if host.strip()
        )

    @property
    def allowed_origin_list(self) -> tuple[str, ...]:
        return tuple(
            origin.strip().rstrip("/")
            for origin in self.allowed_origins.split(",")
            if origin.strip()
        )

    @property
    def cf_access_allowed_email_list(self) -> tuple[str, ...]:
        return tuple(
            email.strip().lower()
            for email in self.cf_access_allowed_emails.split(",")
            if email.strip()
        )

    @property
    def access_auth_enabled(self) -> bool:
        return bool(self.cf_access_team_domain and self.cf_access_aud)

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

    @model_validator(mode="after")
    def _validate_access_control(self) -> "Settings":
        # Normaliza o team domain: aceita "equipe",
        # "equipe.cloudflareaccess.com" ou a URL completa; guarda só o
        # rótulo da equipe, que é o que monta issuer/JWKS.
        team = self.cf_access_team_domain.strip().lower()
        team = re.sub(r"^https?://", "", team).rstrip("/")
        team = team.removesuffix(".cloudflareaccess.com")
        if team and not re.fullmatch(r"[a-z0-9][a-z0-9-]*", team):
            raise ValueError(
                "CF_ACCESS_TEAM_DOMAIN inválido: use o rótulo da equipe "
                "(ex.: minhaequipe) ou minhaequipe.cloudflareaccess.com."
            )
        object.__setattr__(self, "cf_access_team_domain", team)
        object.__setattr__(self, "cf_access_aud", self.cf_access_aud.strip())
        if bool(team) != bool(self.cf_access_aud):
            raise ValueError(
                "CF_ACCESS_TEAM_DOMAIN e CF_ACCESS_AUD andam juntos: "
                "configurar um só deixaria a API exposta sem validação "
                "do JWT do Access (issue #64)."
            )
        if self.require_access_auth and not self.access_auth_enabled:
            raise ValueError(
                "REQUIRE_ACCESS_AUTH=true exige CF_ACCESS_TEAM_DOMAIN e "
                "CF_ACCESS_AUD configurados; sem eles a API não sobe "
                "(issue #64)."
            )
        if self.cf_access_allowed_emails.strip() and not self.access_auth_enabled:
            raise ValueError(
                "CF_ACCESS_ALLOWED_EMAILS sem CF_ACCESS_TEAM_DOMAIN/"
                "CF_ACCESS_AUD não protege nada; configure o Access "
                "inteiro ou remova a allowlist (issue #64)."
            )
        if not self.trusted_host_list:
            raise ValueError(
                "TRUSTED_HOSTS vazio recusaria todo Host; defina ao "
                "menos o hostname local/público esperado (issue #64)."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
