"""Correções OWASP de baixo risco (2026-12-17): testes de regressão.

Cobre SESSION_SECRET forte, headers/cache/request-id, scraper
(redirect/limites/URL), OAuth sem state no corpo, limites de entrada,
yt-dlp, confinamento de caminho, retenção com root obrigatório,
redação de extras de log, safeHttpUrl na UI e Compose em loopback.
"""

import io
import json
import logging
import types
import urllib.request
from email.message import Message
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app.main as main
from app.api import auth as auth_api
from app.api.setlists import ReorderRequest
from app.core import observability as obs
from app.core.config import Settings
from app.core.paths import confined_path, validate_video_id
from app.services import audio_processor
from app.services.cifra_scraper import (
    CifraScraperError,
    _AllowedRedirectHandler,
    _decode,
    fetch_cifra,
    validate_cifra_url,
)
from app.services.retention import CleanupPlan, apply_cleanup
from app.services.section_editing import SectionEditError, validate_cifra_sections

SRC = Path(__file__).resolve().parents[1]


# --- SESSION_SECRET -------------------------------------------------------


@pytest.mark.parametrize(
    "secret",
    ["", "curto", "change-me-in-production", "change-me-" + "x" * 40, "a" * 64],
)
def test_session_secret_fraco_recusado(secret):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, session_secret=secret)


def test_session_secret_forte_aceito():
    settings = Settings(
        _env_file=None, session_secret="segredo-fake-de-teste-nao-usar-em-producao-123"
    )
    assert settings.session_secret


def test_session_secret_fraco_so_com_excecao_explicita():
    settings = Settings(
        _env_file=None,
        session_secret="curto",
        allow_insecure_session_secret=True,
    )
    assert settings.allow_insecure_session_secret is True


# --- Headers / cache / request-id -----------------------------------------


def test_headers_de_seguranca_na_home():
    response = TestClient(main.app).get("/")
    assert response.status_code == 200
    csp = response.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "camera=()" in response.headers["permissions-policy"]


def test_api_e_health_sem_cache():
    client = TestClient(main.app, raise_server_exceptions=False)
    assert client.get("/api/nao-existe").headers["cache-control"] == "no-store"
    assert client.get("/health").headers["cache-control"] == "no-store"


def test_request_id_invalido_e_substituido():
    client = TestClient(main.app)
    response = client.get("/", headers={"X-Request-Id": "a b" * 40})
    assert response.headers["x-request-id"] != "a b" * 40
    assert len(response.headers["x-request-id"]) <= 64
    ok = client.get("/", headers={"X-Request-Id": "req-123_ok.1"})
    assert ok.headers["x-request-id"] == "req-123_ok.1"


# --- Scraper ---------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://user:pass@www.cifraclub.com.br/artista/musica/",
        "https://www.cifraclub.com.br:8443/artista/musica/",
        "https://www.cifraclub.com.br/artista/../musica/",
        "https://www.cifraclub.com.br/artista/%2e%2e/musica/",
        "https://www.cifraclub.com.br/artista/musica%2f..%2fsegredo/",
        "https://www.cifraclub.com.br\\@evil.example/artista/musica/",
        "https://www.cifraclub.com.br/artista/mu sica/",
    ],
)
def test_validate_cifra_url_rejeita_abuso(url):
    with pytest.raises(CifraScraperError):
        validate_cifra_url(url)


def test_validate_cifra_url_aceita_porta_443():
    url = "https://www.cifraclub.com.br:443/artista/musica/"
    assert validate_cifra_url(url) == url


def test_redirect_so_para_host_permitido():
    handler = _AllowedRedirectHandler()
    req = urllib.request.Request("https://www.cifraclub.com.br/artista/musica/")
    for target in (
        "https://evil.example/artista/musica/",
        "http://www.cifraclub.com.br/artista/musica/",
        "//evil.example/artista/musica/",
    ):
        with pytest.raises(CifraScraperError):
            handler.redirect_request(req, None, 302, "Found", {}, target)
    allowed = handler.redirect_request(
        req, None, 302, "Found", {}, "/artista/outra-musica/"
    )
    assert allowed.full_url == "https://www.cifraclub.com.br/artista/outra-musica/"


class _FakeResponse:
    def __init__(self, body: bytes, final_url: str | None = None):
        self._body = body
        self.headers = Message()
        self.headers["Content-Type"] = "text/html; charset=utf-8"
        self._final_url = final_url

    def read(self, size=-1):
        return self._body if size is None or size < 0 else self._body[:size]

    def geturl(self):
        return self._final_url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_decode_respeita_limite_de_bytes():
    with pytest.raises(CifraScraperError):
        _decode(_FakeResponse(b"x" * 100), max_bytes=10)
    assert _decode(_FakeResponse(b"ok"), max_bytes=10) == "ok"


def test_fetch_rejeita_url_final_fora_da_allowlist(tmp_path):
    def opener(request, timeout=None):
        if request.full_url.endswith("/robots.txt"):
            return _FakeResponse(
                b"User-agent: *\nDisallow: /api/\n",
                "https://www.cifraclub.com.br/robots.txt",
            )
        return _FakeResponse(
            b"<html><body><pre>G</pre></body></html>",
            "https://evil.example/artista/musica/",
        )

    with pytest.raises(CifraScraperError):
        fetch_cifra(
            "https://www.cifraclub.com.br/artista/musica/",
            cache_dir=tmp_path,
            _opener=opener,
            _sleep=lambda seconds: None,
        )


# --- OAuth -----------------------------------------------------------------


def test_oauth_nao_devolve_state_no_corpo(monkeypatch):
    flow = types.SimpleNamespace(
        authorization_url=lambda **kwargs: (
            "https://accounts.google.com/o/oauth2/auth?state=abc",
            "abc",
        )
    )
    monkeypatch.setattr(auth_api, "build_oauth_flow", lambda: flow)
    request = types.SimpleNamespace(session={})
    body = auth_api.google_auth(request)
    assert "state" not in body
    assert request.session["google_oauth_state"] == "abc"


# --- Limites de entrada -----------------------------------------------------


def _sections_payload(**overrides):
    data = {
        "sections": [
            {"name": "Verso", "lines": [{"text": "linha", "backing_vocal": False}]}
        ],
        "sequence": [{"name": "Verso", "section_index": 0, "is_repeat": False}],
        "chords": [],
        "solo_markers": [],
    }
    data.update(overrides)
    return data


def test_sections_limites():
    assert validate_cifra_sections(_sections_payload())
    with pytest.raises(SectionEditError):
        validate_cifra_sections(
            _sections_payload(
                sections=[
                    {"name": f"S{i}", "lines": [{"text": "x"}]} for i in range(201)
                ]
            )
        )
    with pytest.raises(SectionEditError):
        validate_cifra_sections(
            _sections_payload(
                sections=[{"name": "Verso", "lines": [{"text": "x" * 2001}]}]
            )
        )
    with pytest.raises(SectionEditError):
        validate_cifra_sections(
            _sections_payload(chords=[{"chord": "G"}] * 20_001)
        )


def test_reorder_setlist_tem_teto():
    assert ReorderRequest(item_ids=[1, 2, 3]).item_ids == [1, 2, 3]
    with pytest.raises(ValidationError):
        ReorderRequest(item_ids=list(range(501)))


# --- yt-dlp / caminhos / retenção -------------------------------------------


def test_yt_dlp_sem_playlist_e_com_separador(monkeypatch, tmp_path):
    captured = {}

    def fake_run(command, timeout=None):
        captured["command"] = command
        # download_audio confere o arquivo gerado (#65).
        template = command[command.index("--output") + 1]
        Path(template.replace("%(ext)s", "wav")).write_bytes(b"fake")
        return types.SimpleNamespace(stdout="Título\n")

    monkeypatch.setattr(audio_processor, "run_command", fake_run)
    track = types.SimpleNamespace(
        youtube_url="https://www.youtube.com/watch?v=abcdefghijk",
        video_id="abcdefghijk",
        title=None,
    )
    audio_processor.download_audio(track, tmp_path / "raw" / "abcdefghijk.wav")
    command = captured["command"]
    assert "--no-playlist" in command
    assert command[-2:] == ["--", track.youtube_url]


@pytest.mark.parametrize(
    "video_id", ["../segredo", "a/b", "a\\b", "", ".", "..", "a b", "a" * 65]
)
def test_video_id_invalido_recusado(video_id):
    with pytest.raises(ValueError):
        validate_video_id(video_id)


def test_confined_path_recusa_fuga(tmp_path):
    assert confined_path(tmp_path, "raw", "abc.wav").parent.name == "raw"
    with pytest.raises(ValueError):
        confined_path(tmp_path, "..", "fora.txt")


def test_apply_cleanup_exige_root(tmp_path):
    plan = CleanupPlan(items=(), kept_count=0, generated_at=None)
    with pytest.raises(TypeError):
        apply_cleanup(plan, confirm=True)  # type: ignore[call-arg]
    with pytest.raises(ValueError):
        apply_cleanup(plan, root=None, confirm=True)  # type: ignore[arg-type]


# --- Log / UI / Compose ------------------------------------------------------


def test_extras_de_log_fora_da_allowlist_sao_descartados():
    stream = io.StringIO()
    logger = logging.getLogger("tabflow.test-owasp")
    logger.handlers.clear()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(obs.JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    logger.info(
        "evento",
        extra={
            "access_token": "valor-secreto",
            "detail": "GET https://x.test/?token=valor-secreto",
            "nested": {"password": "valor-secreto", "stage": "audio"},
        },
    )
    payload = json.loads(stream.getvalue())
    assert "valor-secreto" not in stream.getvalue()
    # Allowlist (#74): campo desconhecido é descartado inteiro, nem
    # redigido aparece — mais forte que a redação por padrão anterior.
    assert "access_token" not in payload
    assert "detail" not in payload
    assert "nested" not in payload


def test_render_links_usa_safe_http_url():
    html = (SRC / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "safeHttpUrl(track.google_doc_url)" in html
    assert "driveUrls.map(safeHttpUrl)" in html
    assert "docLink.href = track.google_doc_url" not in html


def test_compose_local_so_loopback():
    compose = (SRC / "docker-compose.yml").read_text(encoding="utf-8")
    assert '"127.0.0.1:8000:8000"' in compose
    assert '"8000:8000"' not in compose
