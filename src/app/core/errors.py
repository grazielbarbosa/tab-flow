"""Classificação de erros do pipeline com mensagens públicas seguras.

Problema (issue #13): ``tasks.py`` gravava ``error_message=str(exc)`` e a API
expunha esse texto. Exceções de subprocesso carregam stderr completo (caminhos
locais, URLs com token, detalhe interno) — nada disso pode ir para o usuário.

Este módulo separa os dois públicos:

- **Mensagem pública**: curta, em pt-BR, por categoria do pipeline. Nunca
  inclui texto da exceção original.
- **Detalhe para log**: tipo + mensagem da exceção, com padrões sensíveis
  redigidos (tokens em URL/query, bearer, segredos) e truncado.

Uso típico no worker::

    public, detail = describe_error(exc, stage=track.status)
    logger.exception("track %s falhou: %s", track.id, detail)
    track.error_message = public
"""

from __future__ import annotations

import enum
import re
import subprocess


class ErrorCategory(str, enum.Enum):
    DOWNLOAD = "download"
    SEPARATION = "separacao"
    TRANSCRIPTION = "transcricao"
    PUBLISHING = "publicacao"
    CONFIGURATION = "configuracao"
    UNKNOWN = "desconhecido"


PUBLIC_MESSAGES: dict[ErrorCategory, str] = {
    ErrorCategory.DOWNLOAD: "Não foi possível baixar o áudio do vídeo. Confira o link e tente novamente.",
    ErrorCategory.SEPARATION: "Falha ao separar os instrumentos do áudio. Tente novamente; se persistir, tente outro vídeo.",
    ErrorCategory.TRANSCRIPTION: "Falha ao transcrever o áudio para notas/tablatura. Tente novamente; se persistir, tente outro vídeo.",
    ErrorCategory.PUBLISHING: "Falha ao publicar o resultado no Google Docs/Drive. Confira a autorização do Google e tente novamente.",
    ErrorCategory.CONFIGURATION: "Configuração incompleta no servidor (credenciais ou dependências). Avise o responsável pelo app.",
    ErrorCategory.UNKNOWN: "Algo deu errado no processamento. Tente novamente; se persistir, avise o responsável pelo app.",
}

# Etapa do pipeline (TrackStatus) -> categoria pública.
_STAGE_CATEGORIES: dict[str, ErrorCategory] = {
    "PENDING": ErrorCategory.UNKNOWN,
    "DOWNLOADING": ErrorCategory.DOWNLOAD,
    "SEPARATING": ErrorCategory.SEPARATION,
    "TRANSCRIBING": ErrorCategory.TRANSCRIPTION,
    "UPLOADING": ErrorCategory.PUBLISHING,
    "COMPLETED": ErrorCategory.UNKNOWN,
    "FAILED": ErrorCategory.UNKNOWN,
    # Aliases em pt-BR / nomes de etapa livres.
    "download": ErrorCategory.DOWNLOAD,
    "separacao": ErrorCategory.SEPARATION,
    "separação": ErrorCategory.SEPARATION,
    "transcricao": ErrorCategory.TRANSCRIPTION,
    "transcrição": ErrorCategory.TRANSCRIPTION,
    "publicacao": ErrorCategory.PUBLISHING,
    "publicação": ErrorCategory.PUBLISHING,
    "configuracao": ErrorCategory.CONFIGURATION,
    "configuração": ErrorCategory.CONFIGURATION,
}

# Sinais no texto/tipo da exceção que indicam categoria, independente da etapa.
# Ordem importa: configuração e publicação antes das etapas de áudio.
_TEXT_SIGNALS: tuple[tuple[re.Pattern[str], ErrorCategory], ...] = (
    (
        re.compile(
            r"credentials are not configured|client_secret|oauth|refresh_token|"
            r"no such file or directory:.*(?:ffmpeg|yt-dlp|demucs|basic-pitch)|"
            r"command not found|executable.*not found|SESSION_SECRET",
            re.IGNORECASE,
        ),
        ErrorCategory.CONFIGURATION,
    ),
    (
        re.compile(r"googleapiclient|docs\.googleapis|drive\.googleapis|HttpError", re.IGNORECASE),
        ErrorCategory.PUBLISHING,
    ),
    (re.compile(r"yt-dlp|youtube", re.IGNORECASE), ErrorCategory.DOWNLOAD),
    (re.compile(r"demucs|stem", re.IGNORECASE), ErrorCategory.SEPARATION),
    (
        re.compile(r"basic-pitch|music21|librosa|midi|musicxml", re.IGNORECASE),
        ErrorCategory.TRANSCRIPTION,
    ),
)

_SENSITIVE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Query string sensível em URL: ?token=..., &access_token=..., etc.
    (
        re.compile(
            r"([?&](?:access_token|refresh_token|token|api_key|key|secret|password|auth|sig|signature)=)[^&\s'\"]+",
            re.IGNORECASE,
        ),
        r"\1[redigido]",
    ),
    # Authorization: Bearer xxx / Bearer xxx solto.
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]+", re.IGNORECASE), r"\1[redigido]"),
    # chave=valor / chave: valor para nomes sensíveis.
    (
        re.compile(
            r"\b(access_token|refresh_token|api_key|client_secret|password|passwd|secret|token)"
            r"(\s*[:=]\s*)[^\s,;&'\"]+",
            re.IGNORECASE,
        ),
        r"\1\2[redigido]",
    ),
    # Credencial embutida em URL: https://user:pass@host
    (re.compile(r"(https?://)[^/@\s'\"]+:[^/@\s'\"]+@"), r"\1[redigido]@"),
)

_MAX_DETAIL_CHARS = 2000


def redact_sensitive(text: str, max_chars: int = _MAX_DETAIL_CHARS) -> str:
    """Redige padrões sensíveis e trunca. Para log, nunca para o usuário."""
    redacted = text
    for pattern, replacement in _SENSITIVE_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    if len(redacted) > max_chars:
        redacted = redacted[:max_chars] + "… [truncado]"
    return redacted


def categorize_error(exc: BaseException, stage: object | None = None) -> ErrorCategory:
    """Classifica a exceção. Etapa conhecida manda; texto só refina casos claros.

    - ``FileNotFoundError``/``PermissionError`` de executável/credencial e
      sinais fortes de configuração/publicação vencem a etapa, porque a ação
      do usuário é outra (configurar/autorizar, não tentar de novo).
    - Nos demais casos, a etapa do pipeline define a categoria.
    - Sem etapa e sem sinal: ``UNKNOWN``.
    """
    text = f"{type(exc).__name__}: {exc}"
    for pattern, category in _TEXT_SIGNALS:
        if pattern.search(text):
            if category in (ErrorCategory.CONFIGURATION, ErrorCategory.PUBLISHING):
                return category
            break
    else:
        pattern = None  # type: ignore[assignment]

    stage_key = getattr(stage, "value", stage)
    if isinstance(stage_key, str) and stage_key in _STAGE_CATEGORIES:
        category = _STAGE_CATEGORIES[stage_key]
        if category is not ErrorCategory.UNKNOWN:
            return category

    if isinstance(exc, (FileNotFoundError, PermissionError)):
        return ErrorCategory.CONFIGURATION
    if isinstance(exc, subprocess.TimeoutExpired):
        # Timeout sem etapa: mantém desconhecido (pode ser qualquer subprocesso).
        return ErrorCategory.UNKNOWN
    if pattern is not None:
        for signal_pattern, category in _TEXT_SIGNALS:
            if signal_pattern.search(text):
                return category
    return ErrorCategory.UNKNOWN


def public_message(category: ErrorCategory) -> str:
    return PUBLIC_MESSAGES[category]


def describe_error(
    exc: BaseException, stage: object | None = None
) -> tuple[str, str]:
    """Retorna ``(mensagem_publica, detalhe_para_log)``.

    A mensagem pública vem só da categoria — nenhum trecho da exceção entra
    nela, então stderr/stack/token não vazam por construção. O detalhe traz
    tipo e texto da exceção redigidos e truncados, para o log do servidor.
    """
    category = categorize_error(exc, stage=stage)
    detail = redact_sensitive(f"{type(exc).__name__}: {exc}")
    return public_message(category), detail
