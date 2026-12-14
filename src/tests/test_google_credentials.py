"""Credenciais do Google: permissão, atomicidade, status e desconexão."""

import json
import os
import stat

import pytest

from app.core.config import settings
from app.services import google_workspace as gw


class FakeCredentials:
    def to_json(self):
        return json.dumps({"token": "fake-access", "refresh_token": "fake-refresh"})


@pytest.fixture()
def credentials_file(tmp_path, monkeypatch):
    path = tmp_path / "segredos" / "google_credentials.json"
    monkeypatch.setattr(settings, "google_credentials_file", str(path))
    return path


def test_salva_com_600_e_diretorio_700(credentials_file):
    gw._save_credentials(FakeCredentials())
    assert stat.S_IMODE(credentials_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(credentials_file.parent.stat().st_mode) == 0o700
    assert json.loads(credentials_file.read_text())["refresh_token"] == "fake-refresh"
    # nenhum temporário sobrando
    assert [p.name for p in credentials_file.parent.iterdir()] == [credentials_file.name]


def test_status_sem_token_e_com_token(credentials_file):
    assert gw.google_auth_status()["authenticated"] is False
    gw._save_credentials(FakeCredentials())
    status = gw.google_auth_status()
    assert status["authenticated"] is True
    assert status["has_refresh_token"] is True
    assert "fake" not in json.dumps(status)  # token nunca aparece


def test_status_arquivo_ilegivel(credentials_file):
    credentials_file.parent.mkdir(parents=True)
    credentials_file.write_text("não é json")
    assert gw.google_auth_status()["authenticated"] is False


def test_desconectar_apaga_e_revoga(credentials_file, monkeypatch):
    gw._save_credentials(FakeCredentials())
    chamadas = {}

    class FakeResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=None):
        chamadas["url"] = request.full_url
        chamadas["body"] = request.data.decode()
        return FakeResponse()

    monkeypatch.setattr(gw.urllib.request, "urlopen", fake_urlopen)
    resultado = gw.disconnect_google()
    assert resultado == {
        "disconnected": True,
        "revoked_remotely": True,
        "token_removed": True,
    }
    assert not credentials_file.exists()
    assert "oauth2.googleapis.com/revoke" in chamadas["url"]
    assert "fake-refresh" in chamadas["body"]


def test_desconectar_sem_rede_ainda_apaga(credentials_file, monkeypatch):
    gw._save_credentials(FakeCredentials())

    def explode(request, timeout=None):
        raise OSError("sem rede")

    monkeypatch.setattr(gw.urllib.request, "urlopen", explode)
    resultado = gw.disconnect_google()
    assert resultado["revoked_remotely"] is False
    assert resultado["token_removed"] is True
    assert not credentials_file.exists()


def test_escopos_minimos():
    assert gw.SCOPES == [
        "https://www.googleapis.com/auth/documents",
        "https://www.googleapis.com/auth/drive.file",
    ]
