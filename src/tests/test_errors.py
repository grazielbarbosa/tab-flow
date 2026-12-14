import subprocess

import pytest

from app.core.errors import (
    ErrorCategory,
    categorize_error,
    describe_error,
    redact_sensitive,
)

STDERR_COM_TOKEN = (
    "yt-dlp failed: ERROR: unable to download video data: "
    "HTTP Error 403: Forbidden https://rr1---sn.googlevideo.com/videoplayback"
    "?expire=123&token=SEGREDO123&sig=abcDEF (ver /home/usuario/storage/raw/x.wav)"
)


def test_mensagem_publica_nao_vaza_stderr_nem_token():
    public, detail = describe_error(RuntimeError(STDERR_COM_TOKEN), stage="DOWNLOADING")
    assert "SEGREDO123" not in public
    assert "googlevideo" not in public
    assert "/home/usuario" not in public
    assert "baixar o áudio" in public
    # O detalhe de log também redige o token, mas mantém contexto útil.
    assert "SEGREDO123" not in detail
    assert "token=[redigido]" in detail
    assert "RuntimeError" in detail


def test_redact_url_bearer_e_chave_valor():
    text = (
        "GET https://api.exemplo.com/v1?access_token=abc123&ok=1 "
        "Authorization: Bearer xyz.789 client_secret: shhh "
        "https://user:senha@host.exemplo.com/x"
    )
    redacted = redact_sensitive(text)
    for segredo in ("abc123", "xyz.789", "shhh", "senha"):
        assert segredo not in redacted
    assert "ok=1" in redacted


def test_redact_trunca_texto_longo():
    redacted = redact_sensitive("x" * 5000)
    assert len(redacted) < 2100
    assert redacted.endswith("[truncado]")


@pytest.mark.parametrize(
    "stage,category",
    [
        ("DOWNLOADING", ErrorCategory.DOWNLOAD),
        ("SEPARATING", ErrorCategory.SEPARATION),
        ("TRANSCRIBING", ErrorCategory.TRANSCRIPTION),
        ("UPLOADING", ErrorCategory.PUBLISHING),
    ],
)
def test_categoria_pela_etapa(stage, category):
    assert categorize_error(RuntimeError("falhou"), stage=stage) is category


def test_categoria_por_sinal_no_texto_sem_etapa():
    assert categorize_error(RuntimeError("demucs.separate crashed")) is ErrorCategory.SEPARATION
    assert categorize_error(RuntimeError("basic-pitch failed")) is ErrorCategory.TRANSCRIPTION
    assert categorize_error(RuntimeError("yt-dlp failed for abc")) is ErrorCategory.DOWNLOAD


def test_configuracao_vence_etapa():
    exc = RuntimeError("Google credentials are not configured")
    assert categorize_error(exc, stage="UPLOADING") is ErrorCategory.CONFIGURATION
    public, _ = describe_error(exc, stage="UPLOADING")
    assert "Configuração incompleta" in public


def test_arquivo_ausente_e_configuracao():
    assert categorize_error(FileNotFoundError("ffmpeg")) is ErrorCategory.CONFIGURATION


def test_fallback_desconhecido():
    public, detail = describe_error(ValueError("algo estranho token=abc"))
    assert "Algo deu errado" in public
    assert "abc" not in public
    assert "token=[redigido]" in detail


def test_timeout_na_etapa_de_download():
    exc = subprocess.TimeoutExpired(cmd="yt-dlp", timeout=3600)
    assert categorize_error(exc, stage="DOWNLOADING") is ErrorCategory.DOWNLOAD
