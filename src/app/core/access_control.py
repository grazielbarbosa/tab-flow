"""Controle de acesso na origem (issue #64).

Três barreiras, todas na origem — a borda (Cloudflare Access, caminho B
da #75) não dispensa nenhuma delas:

1. **TrustedHost**: o header ``Host`` precisa estar na allowlist
   configurada (``TRUSTED_HOSTS``). Host estranho (DNS rebinding) é
   recusado com 400 antes de qualquer rota.
2. **CSRF**: método mutável com ``Origin`` de outra origem, ``Origin:
   null`` ou ``Sec-Fetch-Site: cross-site`` é recusado com 403.
   Requisição sem ``Origin`` (curl, cliente não-navegador) não é CSRF
   de navegador e segue — quando exposta, quem a barra é o JWT abaixo.
3. **JWT do Cloudflare Access** (quando configurado): toda rota HTTP,
   sem exceção pública (``/health`` e ``/docs`` incluídos), exige token
   válido do Access — header ``Cf-Access-Jwt-Assertion`` ou cookie
   ``CF_Authorization``. Validação completa na origem: assinatura RS256
   contra o JWKS do team domain, ``iss``, ``aud``, ``exp``/``nbf`` e,
   se configurada, allowlist de e-mails. Sem token ou token inválido:
   401 genérico; e-mail fora da allowlist: 403 genérico; JWKS
   indisponível sem cache: 503 (fecha, nunca abre).

Toda recusa vira evento de segurança no log (``event=security_refusal``
com ``reason`` categórico — nunca token, e-mail, host cru ou payload),
fechando a parte de eventos de segurança que restava da #74.

Sem ``CF_ACCESS_TEAM_DOMAIN``/``CF_ACCESS_AUD`` a autenticação fica
desligada e vale o uso local em loopback (Compose só em 127.0.0.1);
configuração parcial ou ``REQUIRE_ACCESS_AUTH=true`` sem os dois
valores recusa a subida (ver ``config.py``) — expor sem auth tem de ser
impossível por esquecimento, não só desaconselhado.
"""

from __future__ import annotations

import base64
import json
import time
import urllib.request
from typing import Any, Callable
from urllib.parse import urlsplit

from app.core.observability import get_logger

logger = get_logger("security")

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_JWKS_CACHE_SECONDS = 3600
_JWKS_FETCH_TIMEOUT_SECONDS = 5
_JWKS_MAX_BYTES = 256 * 1024
_CLOCK_LEEWAY_SECONDS = 60


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


class AccessTokenError(Exception):
    """Token ausente/inválido (401) ou identidade não permitida (403)."""

    def __init__(self, reason: str, status_code: int = 401):
        super().__init__(reason)
        self.reason = reason
        self.status_code = status_code


class AccessJwksUnavailable(Exception):
    """JWKS inacessível e sem cache válido: recusar fechado (503)."""


def _fetch_jwks(url: str) -> dict[str, Any]:
    request = urllib.request.Request(
        url, headers={"User-Agent": "tab-flow-access-validator"}
    )
    with urllib.request.urlopen(
        request, timeout=_JWKS_FETCH_TIMEOUT_SECONDS
    ) as response:
        body = response.read(_JWKS_MAX_BYTES + 1)
    if len(body) > _JWKS_MAX_BYTES:
        raise ValueError("JWKS maior que o teto")
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
        raise ValueError("JWKS sem lista de chaves")
    return data


class CloudflareAccessValidator:
    """Valida o JWT do Access contra o JWKS do team domain.

    ``fetch_jwks`` é injetável para teste sem rede; em produção busca
    ``https://<team>.cloudflareaccess.com/cdn-cgi/access/certs`` com
    cache de 1h e uma atualização forçada quando o ``kid`` é
    desconhecido (rotação de chave do Access).
    """

    def __init__(
        self,
        *,
        team_domain: str,
        audience: str,
        allowed_emails: tuple[str, ...] = (),
        fetch_jwks: Callable[[str], dict[str, Any]] | None = None,
        now: Callable[[], float] = time.time,
    ):
        self.team_domain = team_domain
        self.audience = audience
        self.allowed_emails = frozenset(e.lower() for e in allowed_emails)
        self.issuer = f"https://{team_domain}.cloudflareaccess.com"
        self.jwks_url = f"{self.issuer}/cdn-cgi/access/certs"
        self._fetch_jwks = fetch_jwks or _fetch_jwks
        self._now = now
        self._keys: dict[str, Any] = {}
        self._keys_fetched_at: float | None = None

    def _load_keys(self, *, force: bool = False) -> dict[str, Any]:
        fresh = (
            self._keys_fetched_at is not None
            and self._now() - self._keys_fetched_at < _JWKS_CACHE_SECONDS
        )
        if fresh and not force:
            return self._keys
        try:
            data = self._fetch_jwks(self.jwks_url)
        except Exception as exc:
            if self._keys:
                # Cache vencido ainda serve melhor que abrir: a chave
                # antiga continua verificando assinatura de verdade.
                return self._keys
            raise AccessJwksUnavailable(str(exc)) from exc
        keys: dict[str, Any] = {}
        for jwk in data["keys"]:
            if not isinstance(jwk, dict):
                continue
            kid = jwk.get("kid")
            if isinstance(kid, str) and jwk.get("kty") == "RSA":
                keys[kid] = jwk
        if not keys:
            if self._keys:
                return self._keys
            raise AccessJwksUnavailable("JWKS sem chave RSA utilizável")
        self._keys = keys
        self._keys_fetched_at = self._now()
        return keys

    def _public_key(self, kid: str):
        from cryptography.hazmat.primitives.asymmetric.rsa import (
            RSAPublicNumbers,
        )

        keys = self._load_keys()
        jwk = keys.get(kid)
        if jwk is None:
            keys = self._load_keys(force=True)
            jwk = keys.get(kid)
        if jwk is None:
            raise AccessTokenError("access_unknown_key")
        try:
            modulus = int.from_bytes(_b64url_decode(jwk["n"]), "big")
            exponent = int.from_bytes(_b64url_decode(jwk["e"]), "big")
        except Exception as exc:
            raise AccessTokenError("access_bad_key") from exc
        return RSAPublicNumbers(exponent, modulus).public_key()

    def validate(self, token: str) -> dict[str, Any]:
        """Devolve as claims ou levanta AccessTokenError/JwksUnavailable."""
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        parts = token.split(".")
        if len(parts) != 3:
            raise AccessTokenError("access_malformed_token")
        header_segment, payload_segment, signature_segment = parts
        try:
            header = json.loads(_b64url_decode(header_segment))
            claims = json.loads(_b64url_decode(payload_segment))
            signature = _b64url_decode(signature_segment)
        except Exception as exc:
            raise AccessTokenError("access_malformed_token") from exc
        if not isinstance(header, dict) or not isinstance(claims, dict):
            raise AccessTokenError("access_malformed_token")
        # Algoritmo fixo: nunca aceitar o que o token pedir (none/HS256
        # com a chave pública como segredo são os ataques clássicos).
        if header.get("alg") != "RS256":
            raise AccessTokenError("access_bad_algorithm")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise AccessTokenError("access_missing_kid")
        public_key = self._public_key(kid)
        try:
            public_key.verify(
                signature,
                f"{header_segment}.{payload_segment}".encode("ascii"),
                padding.PKCS1v15(),
                hashes.SHA256(),
            )
        except InvalidSignature as exc:
            raise AccessTokenError("access_bad_signature") from exc
        except Exception as exc:
            raise AccessTokenError("access_bad_signature") from exc

        if claims.get("iss") != self.issuer:
            raise AccessTokenError("access_bad_issuer")
        audience = claims.get("aud")
        audiences = audience if isinstance(audience, list) else [audience]
        if self.audience not in audiences:
            raise AccessTokenError("access_bad_audience")
        now = self._now()
        expires = claims.get("exp")
        if not isinstance(expires, (int, float)) or now > expires + _CLOCK_LEEWAY_SECONDS:
            raise AccessTokenError("access_expired")
        not_before = claims.get("nbf")
        if isinstance(not_before, (int, float)) and now + _CLOCK_LEEWAY_SECONDS < not_before:
            raise AccessTokenError("access_not_yet_valid")
        if self.allowed_emails:
            email = claims.get("email")
            if not isinstance(email, str) or email.lower() not in self.allowed_emails:
                raise AccessTokenError("access_email_not_allowed", status_code=403)
        return claims


def _header(headers: dict[bytes, bytes], name: bytes) -> str:
    return headers.get(name, b"").decode("latin-1").strip()


def _cookie_value(cookie_header: str, name: str) -> str | None:
    for part in cookie_header.split(";"):
        key, separator, value = part.strip().partition("=")
        if separator and key == name and value:
            return value
    return None


class AccessControlMiddleware:
    """ASGI puro: TrustedHost + CSRF + JWT do Access (se configurado)."""

    def __init__(
        self,
        app,
        *,
        trusted_hosts: tuple[str, ...],
        allowed_origins: tuple[str, ...] = (),
        validator: CloudflareAccessValidator | None = None,
    ):
        self.app = app
        self.trusted_hosts = frozenset(h.lower() for h in trusted_hosts)
        self.allowed_origins = frozenset(o.rstrip("/") for o in allowed_origins)
        self.validator = validator

    async def _refuse(self, send, status_code: int, detail: str) -> None:
        body = json.dumps({"detail": detail}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status_code,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    def _log_refusal(self, method: str, reason: str, status_code: int) -> None:
        # Só categoria: host/origin/e-mail/token nunca entram no log.
        logger.warning(
            "requisição recusada pelo controle de acesso",
            extra={
                "event": "security_refusal",
                "method": method,
                "reason": reason,
                "status_code": status_code,
                "outcome": "refused",
            },
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = (scope.get("method") or "").upper()
        headers = dict(scope.get("headers") or [])

        # 1. TrustedHost (anti DNS rebinding).
        host = _header(headers, b"host").lower()
        hostname = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        if hostname not in self.trusted_hosts and host not in self.trusted_hosts:
            self._log_refusal(method, "untrusted_host", 400)
            await self._refuse(send, 400, "host não permitido")
            return

        # 2. CSRF em método mutável.
        if method in _MUTATING_METHODS:
            fetch_site = _header(headers, b"sec-fetch-site").lower()
            origin = _header(headers, b"origin")
            csrf_reason = None
            if fetch_site == "cross-site":
                csrf_reason = "csrf_cross_site"
            elif origin:
                if origin == "null":
                    csrf_reason = "csrf_null_origin"
                elif origin.rstrip("/") not in self.allowed_origins:
                    origin_host = urlsplit(origin).netloc.lower()
                    if not origin_host or origin_host != host:
                        csrf_reason = "csrf_origin_mismatch"
            if csrf_reason:
                self._log_refusal(method, csrf_reason, 403)
                await self._refuse(send, 403, "origem não permitida")
                return

        # 3. JWT do Access em toda rota, sem exceção pública.
        if self.validator is not None:
            token = _header(headers, b"cf-access-jwt-assertion") or _cookie_value(
                _header(headers, b"cookie"), "CF_Authorization"
            )
            if not token:
                self._log_refusal(method, "access_token_missing", 401)
                await self._refuse(send, 401, "não autorizado")
                return
            try:
                self.validator.validate(token)
            except AccessJwksUnavailable:
                self._log_refusal(method, "access_jwks_unavailable", 503)
                await self._refuse(send, 503, "autenticação indisponível")
                return
            except AccessTokenError as exc:
                self._log_refusal(method, exc.reason, exc.status_code)
                detail = (
                    "não autorizado" if exc.status_code == 401 else "acesso negado"
                )
                await self._refuse(send, exc.status_code, detail)
                return

        await self.app(scope, receive, send)
