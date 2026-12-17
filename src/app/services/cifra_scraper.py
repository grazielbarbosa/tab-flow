"""Scraper da cifra no Cifra Club (cifraclub.com.br).

Extrai artista, título, tom e o corpo da cifra preservando o alinhamento
dos acordes sobre a letra. Só biblioteca padrão: o HTML da página traz a
cifra em um bloco ``<pre>`` com os acordes marcados em ``<b>``.

A extração é separada da rede (``parse_cifra_html``) para ser testável com
fixture offline; ``fetch_cifra`` cuida de validação de URL e download.

Cache e rate-limit (proposta da issue #27, ``docs/conformidade.md``):
HTML bruto em ``cifra-cache/<hash-da-url>.html`` com metadados ao lado
(ETag/Last-Modified), TTL de 30 dias e revalidação condicional depois;
intervalo mínimo global de 2 s ± 0,5 s entre requisições, serializado por
lock de arquivo (vale entre processos do worker); teto brando de
50 fetches/dia; ``429`` respeita ``Retry-After`` com no máximo
2 tentativas; ``403`` é final; ``robots.txt`` conferido e cacheado por
24 h — caminho ``Disallow`` não é buscado. Só a URL que o usuário colou,
só o HTML da página, sem cookies/login.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import random
import re
import time
import urllib.error
import urllib.request
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urljoin, urlparse, urlunparse

ALLOWED_HOSTS = {"cifraclub.com.br", "www.cifraclub.com.br"}
USER_AGENT = "TabFlow/0.1 (uso pessoal; contato via repositorio do projeto)"
KEY_PATTERN = re.compile(r"Tom:\s*([A-G](?:#|b)?m?(?:7M|7|9|11|13)?)\b")
# Acorde como nó inline separado dentro do <pre> (tag varia: b/a/span).
CHORD_PATTERN = re.compile(
    r"^[A-G](?:#|b)?(?:m|maj|min|dim|aug|sus|add)?\d{0,2}(?:M|\([^)]*\))?"
    r"(?:/[A-G](?:#|b)?)?$"
)
INLINE_CHORD_TAGS = {"b", "strong", "a", "span"}


class CifraScraperError(RuntimeError):
    """Erro de extração/download da cifra com mensagem apresentável."""


class CifraForbiddenError(CifraScraperError):
    """403 do Cifra Club: final, sem retry nem troca de identidade."""


class CifraRateLimitError(CifraScraperError):
    """429 persistente ou espera pedida longa demais."""


class CifraDailyLimitError(CifraRateLimitError):
    """Teto diário brando de fetches atingido (proteção contra loop)."""


class CifraRobotsDisallowedError(CifraScraperError):
    """robots.txt proíbe o caminho pedido: não buscar, não contornar."""


# --- Cache / rate-limit (issue #27) ---
CACHE_TTL_SECONDS = 30 * 24 * 3600
ROBOTS_TTL_SECONDS = 24 * 3600
MIN_INTERVAL_SECONDS = 2.0
JITTER_SECONDS = 0.5
DAILY_FETCH_LIMIT = 50
MAX_ATTEMPTS_429 = 2
MAX_RETRY_AFTER_SECONDS = 300
ROBOTS_URL = "https://www.cifraclub.com.br/robots.txt"
# Tetos de leitura: página de cifra e robots são pequenos; resposta maior
# é erro/abuso, não conteúdo — nunca ler sem limite para a memória.
MAX_PAGE_BYTES = 5_000_000
MAX_ROBOTS_BYTES = 262_144
MAX_REDIRECTS = 5


def default_cache_dir() -> Path:
    """Diretório do cache: ``TABFLOW_CIFRA_CACHE_DIR`` ou ``storage/cifra-cache``."""
    configured = os.environ.get("TABFLOW_CIFRA_CACHE_DIR")
    return Path(configured) if configured else Path("storage") / "cifra-cache"


def normalize_cifra_url(url: str) -> str:
    """URL canônica para cache: host sem ``www``, sem query/fragmento."""
    parsed = urlparse(validate_cifra_url(url))
    path = parsed.path if parsed.path.endswith("/") else parsed.path + "/"
    return urlunparse(("https", "cifraclub.com.br", path, "", "", ""))


@dataclass(frozen=True)
class ChordSpan:
    """Posição de um acorde dentro de uma linha da cifra."""

    line: int
    start: int
    end: int
    chord: str


@dataclass(frozen=True)
class Cifra:
    artist: str | None
    title: str | None
    key: str | None
    body: str
    chords: tuple[ChordSpan, ...] = field(default_factory=tuple)
    source_url: str | None = None

    @property
    def lines(self) -> list[str]:
        return self.body.split("\n")


class _CifraHTMLParser(HTMLParser):
    """Coleta título/artista e o maior bloco <pre> com os acordes em <b>."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.artist_parts: list[str] = []
        self.meta: dict[str, str] = {}
        self._capture: str | None = None  # "title" | "artist"
        self._pre_depth = 0
        self._in_bold = 0
        self._pre_chunks: list[tuple[str, bool]] = []  # (texto, é_acorde)
        self.pre_blocks: list[list[tuple[str, bool]]] = []
        self.page_text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        if tag == "meta":
            prop = attr.get("property") or attr.get("name")
            if prop and attr.get("content"):
                self.meta[prop] = attr["content"]  # type: ignore[assignment]
        elif tag == "h1":
            self._capture = "title"
        elif tag == "h2":
            self._capture = "artist"
        elif tag == "pre":
            self._pre_depth += 1
            if self._pre_depth == 1:
                self._pre_chunks = []
        elif tag in INLINE_CHORD_TAGS and self._pre_depth:
            self._in_bold += 1
        elif tag == "br" and self._pre_depth:
            self._pre_chunks.append(("\n", False))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("h1", "h2"):
            self._capture = None
        elif tag == "pre" and self._pre_depth:
            self._pre_depth -= 1
            if self._pre_depth == 0:
                self.pre_blocks.append(self._pre_chunks)
                self._pre_chunks = []
        elif tag in INLINE_CHORD_TAGS and self._pre_depth and self._in_bold:
            self._in_bold -= 1

    def handle_data(self, data: str) -> None:
        if self._capture == "title":
            self.title_parts.append(data)
        elif self._capture == "artist":
            self.artist_parts.append(data)
        if self._pre_depth:
            self._pre_chunks.append((data, self._in_bold > 0 and bool(CHORD_PATTERN.match(data.strip()))))
        else:
            self.page_text_parts.append(data)


def _clean(text: str | None) -> str | None:
    if not text:
        return None
    cleaned = re.sub(r"\s+", " ", text).strip()
    return cleaned or None


def _body_and_chords(chunks: list[tuple[str, bool]]) -> tuple[str, tuple[ChordSpan, ...]]:
    lines: list[str] = [""]
    chords: list[ChordSpan] = []
    for text, is_chord in chunks:
        for index, part in enumerate(text.split("\n")):
            if index:
                lines.append("")
            if not part:
                continue
            if is_chord:
                start = len(lines[-1])
                chords.append(
                    ChordSpan(line=len(lines) - 1, start=start, end=start + len(part), chord=part)
                )
            lines[-1] += part
    # Remove linhas vazias das bordas e espaços à direita, mantendo o miolo.
    while lines and not lines[0].strip():
        lines.pop(0)
        chords = [
            ChordSpan(c.line - 1, c.start, c.end, c.chord) for c in chords if c.line > 0
        ]
    while lines and not lines[-1].strip():
        lines.pop()
    lines = [line.rstrip() for line in lines]
    return "\n".join(lines), tuple(chords)


def parse_cifra_html(html: str, source_url: str | None = None) -> Cifra:
    """Extrai a cifra do HTML da página. Levanta CifraScraperError se não houver cifra."""
    parser = _CifraHTMLParser()
    parser.feed(html)
    parser.close()

    if not parser.pre_blocks:
        raise CifraScraperError("Página sem bloco de cifra (<pre> não encontrado).")
    chunks = max(parser.pre_blocks, key=lambda block: sum(len(t) for t, _ in block))
    body, chords = _body_and_chords(chunks)
    if not body.strip():
        raise CifraScraperError("Bloco de cifra vazio na página.")

    title = _clean("".join(parser.title_parts))
    artist = _clean("".join(parser.artist_parts))
    og_title = _clean(parser.meta.get("og:title"))
    if og_title and (not title or not artist):
        # Formato típico: "Música - Artista - Cifra Club"
        parts = [p.strip() for p in og_title.split(" - ") if p.strip()]
        if parts and parts[-1].lower() == "cifra club":
            parts.pop()
        if len(parts) >= 2:
            title = title or parts[0]
            artist = artist or parts[-1]
        elif parts:
            title = title or parts[0]

    page_text = " ".join(parser.page_text_parts)
    key_match = KEY_PATTERN.search(page_text)
    key = key_match.group(1) if key_match else None

    return Cifra(
        artist=artist,
        title=title,
        key=key,
        body=body,
        chords=chords,
        source_url=source_url,
    )


def _validate_fetch_url(url: str, *, require_song_path: bool) -> str:
    """Valida uma URL que o scraper vai buscar (inicial ou de redirect).

    Só HTTPS nos hosts permitidos, sem userinfo, sem porta diferente de
    443, sem caracteres de controle/espaço/backslash e sem segmentos
    ``.``/``..`` (inclusive percent-encoded) no caminho.
    """
    candidate = url.strip()
    if not candidate or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in candidate):
        raise CifraScraperError("URL inválida para busca de cifra.")
    if "\\" in candidate:
        raise CifraScraperError("URL inválida para busca de cifra.")
    parsed = urlparse(candidate)
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or hostname not in ALLOWED_HOSTS:
        raise CifraScraperError("URL deve ser uma página de cifra do cifraclub.com.br.")
    if parsed.username or parsed.password:
        raise CifraScraperError("URL de cifra não pode conter credenciais.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise CifraScraperError("URL de cifra com porta inválida.") from exc
    if port not in (None, 443):
        raise CifraScraperError("URL de cifra só pode usar a porta 443.")
    segments = [seg for seg in parsed.path.split("/") if seg]
    for segment in segments:
        decoded = unquote(segment)
        if decoded in (".", "..") or "/" in decoded or "\\" in decoded:
            raise CifraScraperError("URL de cifra com caminho inválido.")
    if require_song_path and len(segments) < 2:
        raise CifraScraperError("URL deve apontar para uma música (artista/música).")
    return candidate


def validate_cifra_url(url: str) -> str:
    return _validate_fetch_url(url, require_song_path=True)


class _AllowedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect só para HTTPS/host permitido; o resto é recusado.

    Sem isto, o ``urlopen`` padrão seguiria um 3xx para qualquer host
    (SSRF via página comprometida/redirect aberto).
    """

    max_redirections = MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        absolute = urljoin(req.full_url, newurl)
        _validate_fetch_url(absolute, require_song_path=False)
        return super().redirect_request(req, fp, code, msg, headers, absolute)


def _default_opener():
    return urllib.request.build_opener(_AllowedRedirectHandler()).open


def _check_final_url(response, *, require_song_path: bool) -> None:
    """Defesa em profundidade: a URL final (pós-redirect) também valida."""
    geturl = getattr(response, "geturl", None)
    if callable(geturl):
        final = geturl()
        if final:
            _validate_fetch_url(final, require_song_path=require_song_path)


@dataclass
class _CacheEntry:
    html: str
    fetched_at: float
    etag: str | None = None
    last_modified: str | None = None


def _cache_paths(cache_dir: Path, normalized_url: str) -> tuple[Path, Path]:
    digest = hashlib.sha256(normalized_url.encode("utf-8")).hexdigest()
    return cache_dir / f"{digest}.html", cache_dir / f"{digest}.json"


def _read_cache(cache_dir: Path, normalized_url: str) -> _CacheEntry | None:
    html_path, meta_path = _cache_paths(cache_dir, normalized_url)
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        html = html_path.read_text(encoding="utf-8")
        return _CacheEntry(
            html=html,
            fetched_at=float(meta["fetched_at"]),
            etag=meta.get("etag"),
            last_modified=meta.get("last_modified"),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None  # cache corrompido/ausente = miss, nunca erro


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _write_cache(cache_dir: Path, normalized_url: str, entry: _CacheEntry) -> None:
    html_path, meta_path = _cache_paths(cache_dir, normalized_url)
    _write_atomic(html_path, entry.html)
    _write_atomic(
        meta_path,
        json.dumps(
            {
                "url": normalized_url,
                "fetched_at": entry.fetched_at,
                "etag": entry.etag,
                "last_modified": entry.last_modified,
            }
        ),
    )


class _FetchGate:
    """Serializa fetches entre processos e impõe intervalo/teto diário.

    Estado em ``.rate-state.json`` no diretório do cache, protegido por
    ``flock`` — o lock é mantido durante toda a seção de rede, então dois
    workers nunca buscam ao mesmo tempo.
    """

    def __init__(self, cache_dir: Path, clock, sleep, rng) -> None:
        self.cache_dir = cache_dir
        self.clock = clock
        self.sleep = sleep
        self.rng = rng
        self._lock_file = None

    def __enter__(self) -> "_FetchGate":
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._lock_file = open(self.cache_dir / ".fetch.lock", "w")
        fcntl.flock(self._lock_file, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc) -> None:
        if self._lock_file is not None:
            fcntl.flock(self._lock_file, fcntl.LOCK_UN)
            self._lock_file.close()
            self._lock_file = None

    def _state(self) -> dict:
        try:
            return json.loads(
                (self.cache_dir / ".rate-state.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            return {}

    def _save_state(self, state: dict) -> None:
        _write_atomic(self.cache_dir / ".rate-state.json", json.dumps(state))

    def wait_turn(self, min_interval: float = MIN_INTERVAL_SECONDS) -> None:
        """Espera o intervalo mínimo desde a última requisição (com jitter)."""
        state = self._state()
        last = float(state.get("last_request_at", 0))
        jitter = self.rng.uniform(-JITTER_SECONDS, JITTER_SECONDS)
        wait = last + min_interval + jitter - self.clock()
        if wait > 0:
            self.sleep(wait)
        state["last_request_at"] = self.clock()
        self._save_state(state)

    def count_page_fetch(self) -> None:
        """Conta um fetch de página no teto diário; estourar é erro legível."""
        state = self._state()
        today = datetime.fromtimestamp(self.clock(), tz=timezone.utc).date().isoformat()
        if state.get("day") != today:
            state["day"] = today
            state["count"] = 0
        if int(state.get("count", 0)) >= DAILY_FETCH_LIMIT:
            raise CifraDailyLimitError(
                f"Teto diário de {DAILY_FETCH_LIMIT} buscas de cifra atingido; "
                "tente de novo amanhã (proteção contra automação em lote)."
            )
        state["count"] = int(state.get("count", 0)) + 1
        self._save_state(state)


def _retry_after_seconds(headers, clock) -> float | None:
    raw = headers.get("Retry-After") if headers is not None else None
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, when.timestamp() - clock())


def _decode(response, max_bytes: int = MAX_PAGE_BYTES) -> str:
    headers = response.headers
    charset = None
    get_charset = getattr(headers, "get_content_charset", None)
    if callable(get_charset):
        charset = get_charset()
    if not charset:
        content_type = headers.get("Content-Type", "") if headers else ""
        match = re.search(r"charset=([\w-]+)", content_type)
        charset = match.group(1) if match else "utf-8"
    declared = headers.get("Content-Length") if headers else None
    if declared is not None:
        try:
            if int(declared) > max_bytes:
                raise CifraScraperError("Resposta do Cifra Club grande demais.")
        except ValueError:
            pass  # Content-Length ilegível: o teto de leitura abaixo vale
    body = response.read(max_bytes + 1)
    if len(body) > max_bytes:
        raise CifraScraperError("Resposta do Cifra Club grande demais.")
    return body.decode(charset, errors="replace")


def _load_robots(cache_dir: Path, gate: _FetchGate, opener, clock, timeout: int):
    """robots.txt cacheado por 24 h; sem cache e sem rede, falha fechado."""
    robots_path = cache_dir / "robots.txt"
    meta_path = cache_dir / "robots.json"
    cached_text: str | None = None
    fetched_at = 0.0
    try:
        cached_text = robots_path.read_text(encoding="utf-8")
        fetched_at = float(json.loads(meta_path.read_text(encoding="utf-8"))["fetched_at"])
    except (OSError, ValueError, KeyError, TypeError):
        cached_text = None

    if cached_text is None or clock() - fetched_at >= ROBOTS_TTL_SECONDS:
        gate.wait_turn()
        request = urllib.request.Request(ROBOTS_URL, headers={"User-Agent": USER_AGENT})
        try:
            with opener(request, timeout=timeout) as response:
                _check_final_url(response, require_song_path=False)
                text = _decode(response, MAX_ROBOTS_BYTES)
        except Exception as exc:
            if cached_text is None:
                raise CifraScraperError(
                    "Não foi possível conferir o robots.txt do Cifra Club; "
                    "sem essa conferência a cifra não é buscada."
                ) from exc
            text = cached_text  # cache vencido ainda vale mais que nada
        else:
            _write_atomic(robots_path, text)
            _write_atomic(meta_path, json.dumps({"fetched_at": clock()}))
            cached_text = text

    parser = urllib.robotparser.RobotFileParser()
    parser.parse(cached_text.splitlines())
    return parser


def fetch_cifra(
    url: str,
    timeout: int = 15,
    *,
    cache_dir: Path | str | None = None,
    force_refresh: bool = False,
    _opener: Callable | None = None,
    _clock: Callable[[], float] | None = None,
    _sleep: Callable[[float], None] | None = None,
    _rng=None,
) -> Cifra:
    """Baixa a página da cifra (com cache/rate-limit) e extrai o conteúdo.

    ``force_refresh=True`` é o pedido explícito de rebuscar (reprocessar);
    mesmo assim a revalidação é condicional quando há ETag/Last-Modified.
    Os parâmetros com ``_`` são injeção para testes (sem rede/relógio real).
    """
    normalized = normalize_cifra_url(url)
    cache_path = Path(cache_dir) if cache_dir is not None else default_cache_dir()
    opener = _opener or _default_opener()
    clock = _clock or time.time
    sleep = _sleep or time.sleep
    rng = _rng or random

    entry = _read_cache(cache_path, normalized)
    if entry and not force_refresh and clock() - entry.fetched_at < CACHE_TTL_SECONDS:
        return parse_cifra_html(entry.html, source_url=normalized)

    with _FetchGate(cache_path, clock, sleep, rng) as gate:
        # Outro processo pode ter buscado enquanto esperávamos o lock.
        entry = _read_cache(cache_path, normalized)
        if entry and not force_refresh and clock() - entry.fetched_at < CACHE_TTL_SECONDS:
            return parse_cifra_html(entry.html, source_url=normalized)

        robots = _load_robots(cache_path, gate, opener, clock, timeout)
        if not robots.can_fetch("TabFlow", normalized):
            raise CifraRobotsDisallowedError(
                "O robots.txt do Cifra Club proíbe buscar esta página; "
                "cole o texto da cifra manualmente."
            )
        crawl_delay = robots.crawl_delay("TabFlow") or robots.crawl_delay("*")
        min_interval = max(MIN_INTERVAL_SECONDS, float(crawl_delay or 0))

        headers = {"User-Agent": USER_AGENT}
        if entry and entry.etag:
            headers["If-None-Match"] = entry.etag
        if entry and entry.last_modified:
            headers["If-Modified-Since"] = entry.last_modified

        attempt = 0
        while True:
            attempt += 1
            gate.count_page_fetch()
            gate.wait_turn(min_interval)
            request = urllib.request.Request(normalized, headers=headers)
            try:
                with opener(request, timeout=timeout) as response:
                    _check_final_url(response, require_song_path=True)
                    html = _decode(response)
                    new_entry = _CacheEntry(
                        html=html,
                        fetched_at=clock(),
                        etag=response.headers.get("ETag"),
                        last_modified=response.headers.get("Last-Modified"),
                    )
                _write_cache(cache_path, normalized, new_entry)
                return parse_cifra_html(html, source_url=normalized)
            except urllib.error.HTTPError as exc:
                if exc.code == 304 and entry is not None:
                    entry.fetched_at = clock()  # renova o TTL sem baixar o corpo
                    _write_cache(cache_path, normalized, entry)
                    return parse_cifra_html(entry.html, source_url=normalized)
                if exc.code == 403:
                    raise CifraForbiddenError(
                        "O Cifra Club bloqueou a busca (HTTP 403). Sem nova "
                        "tentativa: cole o texto da cifra manualmente."
                    ) from exc
                if exc.code == 429:
                    wait = _retry_after_seconds(exc.headers, clock)
                    if wait is None:
                        wait = 60.0 * attempt  # backoff a partir de 60 s
                    if wait > MAX_RETRY_AFTER_SECONDS:
                        raise CifraRateLimitError(
                            "O Cifra Club pediu uma espera longa demais "
                            f"({int(wait)} s); tente mais tarde."
                        ) from exc
                    if attempt >= MAX_ATTEMPTS_429:
                        raise CifraRateLimitError(
                            "O Cifra Club limitou as buscas (HTTP 429) mesmo "
                            "após esperar; tente mais tarde."
                        ) from exc
                    sleep(wait)
                    continue
                raise CifraScraperError(
                    f"Cifra Club respondeu HTTP {exc.code} para a URL."
                ) from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                raise CifraScraperError(
                    "Não foi possível baixar a página da cifra."
                ) from exc
