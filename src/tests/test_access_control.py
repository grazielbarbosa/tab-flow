"""Controle de acesso na origem (issue #64).

TrustedHost e CSRF sempre ativos; JWT do Cloudflare Access validado
na origem quando configurado, em toda rota sem exceção pública.
Chave RSA e JWKS são gerados no teste — nenhuma chamada de rede.
"""

import base64
import json
import time

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app.main as main
from app.core.access_control import (
    AccessControlMiddleware,
    CloudflareAccessValidator,
)
from app.core.config import Settings

TEAM = "equipe-teste"
AUD = "aud-teste-123"
KID = "chave-teste-1"
STRONG_SECRET = "test-only-disposable-secret-0123456789abcdef"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


@pytest.fixture(scope="module")
def rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwks(rsa_key):
    numbers = rsa_key.public_key().public_numbers()
    return {
        "keys": [
            {
                "kid": KID,
                "kty": "RSA",
                "alg": "RS256",
                "n": _b64url(
                    numbers.n.to_bytes((numbers.n.bit_length() + 7) // 8, "big")
                ),
                "e": _b64url(
                    numbers.e.to_bytes((numbers.e.bit_length() + 7) // 8, "big")
                ),
            }
        ]
    }


def _sign(rsa_key, claims, *, kid=KID, alg="RS256"):
    header = {"alg": alg, "kid": kid, "typ": "JWT"}
    signing_input = (
        f"{_b64url(json.dumps(header).encode())}."
        f"{_b64url(json.dumps(claims).encode())}"
    )
    if alg == "none":
        return f"{signing_input}."
    signature = rsa_key.sign(
        signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256()
    )
    return f"{signing_input}.{_b64url(signature)}"


def _claims(**overrides):
    now = int(time.time())
    claims = {
        "iss": f"https://{TEAM}.cloudflareaccess.com",
        "aud": [AUD],
        "exp": now + 3600,
        "nbf": now - 60,
        "email": "dono@exemplo.com",
        "sub": "user-1",
    }
    claims.update(overrides)
    return claims


def _validator(rsa_key, **overrides):
    kwargs = {
        "team_domain": TEAM,
        "audience": AUD,
        "fetch_jwks": lambda url: _jwks(rsa_key),
    }
    kwargs.update(overrides)
    return CloudflareAccessValidator(**kwargs)


def _client(validator=None, trusted_hosts=("testserver",)):
    app = FastAPI()
    app.add_middleware(
        AccessControlMiddleware,
        trusted_hosts=trusted_hosts,
        validator=validator,
    )

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/api/tracks")
    def create():
        return {"ok": True}

    @app.delete("/api/auth/google")
    def revoke():
        return {"ok": True}

    return TestClient(app, raise_server_exceptions=False)


# --- TrustedHost / CSRF (sempre ativos, mesmo sem Access) -------------------


def test_host_estranho_recusado_400():
    client = _client()
    assert client.get("/health", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/health").status_code == 200


def test_csrf_origin_estranha_recusado_403():
    client = _client()
    response = client.post(
        "/api/tracks", headers={"Origin": "https://evil.example"}
    )
    assert response.status_code == 403
    response = client.delete(
        "/api/auth/google", headers={"Origin": "null"}
    )
    assert response.status_code == 403
    response = client.post(
        "/api/tracks", headers={"Sec-Fetch-Site": "cross-site"}
    )
    assert response.status_code == 403


def test_csrf_mesma_origem_e_sem_origin_passam():
    client = _client()
    assert (
        client.post(
            "/api/tracks", headers={"Origin": "http://testserver"}
        ).status_code
        == 200
    )
    # Cliente não-navegador (sem Origin) não é CSRF; exposto, quem
    # barra é o JWT do Access.
    assert client.post("/api/tracks").status_code == 200


def test_main_app_host_estranho_e_csrf():
    client = TestClient(main.app, raise_server_exceptions=False)
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 400
    assert (
        client.post(
            "/api/tracks", headers={"Origin": "https://evil.example"}
        ).status_code
        == 403
    )


def test_docs_desligados_por_padrao():
    client = TestClient(main.app, raise_server_exceptions=False)
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 404


# --- JWT do Access ------------------------------------------------------------


def test_sem_token_401_em_toda_rota(rsa_key):
    client = _client(_validator(rsa_key))
    assert client.get("/health").status_code == 401
    assert client.post("/api/tracks").status_code == 401
    assert client.delete("/api/auth/google").status_code == 401


def test_token_valido_passa_header_e_cookie(rsa_key):
    client = _client(_validator(rsa_key))
    token = _sign(rsa_key, _claims())
    assert (
        client.get(
            "/health", headers={"Cf-Access-Jwt-Assertion": token}
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/health", headers={"Cookie": f"CF_Authorization={token}"}
        ).status_code
        == 200
    )


@pytest.mark.parametrize(
    "claims",
    [
        _claims(exp=int(time.time()) - 3600),
        _claims(aud=["outra-app"]),
        _claims(iss="https://outra.cloudflareaccess.com"),
    ],
)
def test_token_invalido_401(rsa_key, claims):
    client = _client(_validator(rsa_key))
    token = _sign(rsa_key, claims)
    assert (
        client.get(
            "/health", headers={"Cf-Access-Jwt-Assertion": token}
        ).status_code
        == 401
    )


def test_alg_none_e_kid_desconhecido_401(rsa_key):
    client = _client(_validator(rsa_key))
    token_none = _sign(rsa_key, _claims(), alg="none")
    assert (
        client.get(
            "/health", headers={"Cf-Access-Jwt-Assertion": token_none}
        ).status_code
        == 401
    )
    token_kid = _sign(rsa_key, _claims(), kid="nao-existe")
    assert (
        client.get(
            "/health", headers={"Cf-Access-Jwt-Assertion": token_kid}
        ).status_code
        == 401
    )


def test_assinatura_adulterada_401(rsa_key):
    client = _client(_validator(rsa_key))
    token = _sign(rsa_key, _claims())
    header, _payload, signature = token.split(".")
    forged_payload = _b64url(json.dumps(_claims(email="outro@exemplo.com")).encode())
    forged = f"{header}.{forged_payload}.{signature}"
    assert (
        client.get(
            "/health", headers={"Cf-Access-Jwt-Assertion": forged}
        ).status_code
        == 401
    )


def test_email_fora_da_allowlist_403(rsa_key):
    client = _client(
        _validator(rsa_key, allowed_emails=("dono@exemplo.com",))
    )
    token = _sign(rsa_key, _claims(email="intruso@exemplo.com"))
    assert (
        client.get(
            "/health", headers={"Cf-Access-Jwt-Assertion": token}
        ).status_code
        == 403
    )
    token_ok = _sign(rsa_key, _claims())
    assert (
        client.get(
            "/health", headers={"Cf-Access-Jwt-Assertion": token_ok}
        ).status_code
        == 200
    )


def test_jwks_indisponivel_fecha_com_503(rsa_key):
    def broken_fetch(url):
        raise OSError("sem rede")

    client = _client(_validator(rsa_key, fetch_jwks=broken_fetch))
    token = _sign(rsa_key, _claims())
    assert (
        client.get(
            "/health", headers={"Cf-Access-Jwt-Assertion": token}
        ).status_code
        == 503
    )


# --- Configuração fail-closed -------------------------------------------------


def _settings(**overrides):
    kwargs = {"_env_file": None, "session_secret": STRONG_SECRET}
    kwargs.update(overrides)
    return Settings(**kwargs)


def test_config_access_parcial_recusada():
    with pytest.raises(ValidationError):
        _settings(cf_access_team_domain=TEAM)
    with pytest.raises(ValidationError):
        _settings(cf_access_aud=AUD)
    with pytest.raises(ValidationError):
        _settings(require_access_auth=True)
    with pytest.raises(ValidationError):
        _settings(cf_access_allowed_emails="dono@exemplo.com")


def test_config_access_completa_normaliza_team_domain():
    settings = _settings(
        cf_access_team_domain=f"https://{TEAM}.cloudflareaccess.com/",
        cf_access_aud=AUD,
        require_access_auth=True,
        trusted_hosts="localhost,127.0.0.1",
    )
    assert settings.cf_access_team_domain == TEAM
    assert settings.access_auth_enabled is True
    assert settings.docs_enabled is False
    assert settings.trusted_host_list == ("localhost", "127.0.0.1")


def test_chave_privada_nao_vaza_no_jwks(rsa_key):
    # Sanidade do fixture: o JWKS de teste só tem a parte pública.
    pem = rsa_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    assert b"PRIVATE KEY" in pem
    assert "PRIVATE" not in json.dumps(_jwks(rsa_key))
