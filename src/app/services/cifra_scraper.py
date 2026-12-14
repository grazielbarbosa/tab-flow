"""Scraper da cifra no Cifra Club (cifraclub.com.br).

Extrai artista, título, tom e o corpo da cifra preservando o alinhamento
dos acordes sobre a letra. Só biblioteca padrão: o HTML da página traz a
cifra em um bloco ``<pre>`` com os acordes marcados em ``<b>``.

A extração é separada da rede (``parse_cifra_html``) para ser testável com
fixture offline; ``fetch_cifra`` cuida de validação de URL e download.
"""

from __future__ import annotations

import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urlparse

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


def validate_cifra_url(url: str) -> str:
    parsed = urlparse(url.strip())
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or hostname not in ALLOWED_HOSTS:
        raise CifraScraperError("URL deve ser uma página de cifra do cifraclub.com.br.")
    if len([p for p in parsed.path.split("/") if p]) < 2:
        raise CifraScraperError("URL deve apontar para uma música (artista/música).")
    return url.strip()


def fetch_cifra(url: str, timeout: int = 30) -> Cifra:
    """Baixa a página da cifra e extrai o conteúdo."""
    url = validate_cifra_url(url)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            charset = response.headers.get_content_charset() or "utf-8"
            html = response.read().decode(charset, errors="replace")
    except urllib.error.HTTPError as exc:
        raise CifraScraperError(f"Cifra Club respondeu HTTP {exc.code} para a URL.") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise CifraScraperError("Não foi possível baixar a página da cifra.") from exc
    return parse_cifra_html(html, source_url=url)
