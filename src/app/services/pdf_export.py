"""Exportação em PDF imprimível / para tablet (issue #21).

Gera o PDF a partir do ``BuiltDocument`` do ``doc_builder`` (texto +
intervalos de negrito) usando **só a biblioteca padrão**: o PDF é montado
manualmente com as fontes base14 Courier/Courier-Bold (monoespaçadas, sem
precisar embutir fonte) e streams comprimidos com zlib.

Por que não reportlab: ele resolveria o mesmo problema, mas adiciona uma
dependência nova (e suas transitivas) para desenhar texto monoespaçado em
grade fixa — que é exatamente o caso simples que o formato PDF cobre com
fontes base14. O custo da geração manual é não embutir a Roboto Mono do
Google Doc; Courier tem a mesma métrica fixa (0,6 em por caractere), então
o alinhamento acorde-sobre-letra é preservado. Se um dia a fonte embutida
virar requisito, a troca é localizada neste módulo.

Características:
- fonte grande por padrão, encolhendo automaticamente para a linha mais
  longa caber na largura útil (sem quebrar o alinhamento);
- alto contraste (preto no branco), margem confortável para impressão;
- quebra de página sem deixar cabeçalho de seção órfão no rodapé da
  página e sem separar linha de acordes da linha de letra seguinte;
- negrito nos acordes, no título e nos cabeçalhos de seção ``[Nome]``;
- rodapé com "Artista - Música" e "página X de Y";
- várias músicas (setlist) no mesmo PDF, cada uma começando em página nova.
"""

from __future__ import annotations

import re
import zlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Iterable, Sequence

if TYPE_CHECKING:  # pragma: no cover - só para tipagem; em runtime é duck-typed
    from app.services.doc_builder import BuiltDocument

# Tamanhos de página em pontos (1/72").
PAGE_SIZES = {
    "A4": (595.28, 841.89),
    "Letter": (612.0, 792.0),
}

_CHAR_WIDTH_RATIO = 0.6  # Courier: todo caractere tem 0,6 em de largura
_TITLE_SCALE = 1.4
_SECTION_HEADER_RE = re.compile(r"^\[[^\]]+\]\s*$")


@dataclass(frozen=True)
class PdfOptions:
    page: str = "A4"  # "A4" | "Letter"
    orientation: str = "portrait"  # "portrait" | "landscape"
    font_size: float = 14.0  # tamanho alvo; encolhe para caber a maior linha
    min_font_size: float = 6.5
    margin: float = 42.0  # ~15 mm
    line_spacing: float = 1.35
    footer: bool = True
    bold_section_headers: bool = True

    def page_dimensions(self) -> tuple[float, float]:
        try:
            width, height = PAGE_SIZES[self.page]
        except KeyError:
            raise ValueError(f"Página desconhecida: {self.page!r} (use A4 ou Letter)") from None
        if self.orientation == "landscape":
            return height, width
        if self.orientation != "portrait":
            raise ValueError(f"Orientação desconhecida: {self.orientation!r}")
        return width, height


@dataclass
class _Line:
    text: str
    bold_spans: list[tuple[int, int]] = field(default_factory=list)  # colunas [início, fim)
    is_title: bool = False
    is_section_header: bool = False

    @property
    def blank(self) -> bool:
        return not self.text.strip()


@dataclass
class _Song:
    lines: list[_Line]
    footer_label: str
    font_size: float


def _lines_from_document(document: Any, options: PdfOptions) -> list[_Line]:
    """Quebra o texto em linhas e distribui os intervalos de negrito por coluna."""
    text: str = document.text
    bold_ranges = list(getattr(document, "bold_ranges", ()) or ())
    title_range = getattr(document, "title_range", None)

    lines: list[_Line] = []
    offset = 0
    for raw in text.rstrip("\n").split("\n"):
        line_start, line_end = offset, offset + len(raw)
        spans = [
            (max(start, line_start) - line_start, min(end, line_end) - line_start)
            for start, end in ((r.start, r.end) for r in bold_ranges)
            if start < line_end and end > line_start
        ]
        is_title = bool(title_range) and line_start <= title_range.start < line_end
        is_header = bool(_SECTION_HEADER_RE.match(raw.strip()))
        if is_header and options.bold_section_headers and raw.strip():
            start = len(raw) - len(raw.lstrip())
            spans.append((start, start + len(raw.strip())))
        lines.append(
            _Line(
                text=raw,
                bold_spans=sorted(spans),
                is_title=is_title,
                is_section_header=is_header,
            )
        )
        offset = line_end + 1  # o "\n"
    return lines


def _fit_font_size(lines: Sequence[_Line], usable_width: float, options: PdfOptions) -> float:
    """Maior fonte (até o alvo) em que a linha mais longa cabe na largura útil."""
    longest = 0.0
    for line in lines:
        width_chars = len(line.text.rstrip()) * (_TITLE_SCALE if line.is_title else 1.0)
        longest = max(longest, width_chars)
    if longest == 0:
        return options.font_size
    fitted = usable_width / (_CHAR_WIDTH_RATIO * longest)
    return max(options.min_font_size, min(options.font_size, fitted))


def _line_height(line: _Line, font_size: float, options: PdfOptions) -> float:
    scale = _TITLE_SCALE if line.is_title else 1.0
    return font_size * scale * options.line_spacing


def _paginate(song: _Song, usable_height: float, options: PdfOptions) -> list[list[_Line]]:
    """Distribui as linhas em páginas respeitando os keeps.

    - página não começa com linha em branco;
    - cabeçalho de seção não fica sozinho no fim da página;
    - linha de acordes não se separa da linha seguinte (letra).
    """
    pages: list[list[_Line]] = []
    current: list[_Line] = []
    used = 0.0
    lines = song.lines

    def next_content_height(index: int) -> float:
        for following in lines[index + 1 :]:
            if not following.blank:
                return _line_height(following, song.font_size, options)
        return 0.0

    for index, line in enumerate(lines):
        if line.blank and not current:
            continue  # não abre página com branco
        height = _line_height(line, song.font_size, options)
        keep_with_next = 0.0
        if line.is_section_header or line.bold_spans:
            keep_with_next = next_content_height(index)
        if current and used + height + keep_with_next > usable_height:
            # Não cabe (ou caberia só ele, órfão): quebra antes desta linha.
            while current and current[-1].blank:
                current.pop()
            pages.append(current)
            current, used = [], 0.0
            if line.blank:
                continue
        current.append(line)
        used += height
    while current and current[-1].blank:
        current.pop()
    if current or not pages:
        pages.append(current)
    return pages


def _escape_pdf_text(text: str) -> bytes:
    """Codifica em WinAnsi (cp1252 cobre o pt-BR) e escapa a string do PDF."""
    raw = text.encode("cp1252", errors="replace")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _segments(line: _Line) -> list[tuple[str, bool]]:
    """Fatias (texto, negrito) cobrindo a linha inteira, em ordem."""
    if line.is_title:
        return [(line.text, True)]
    segments: list[tuple[str, bool]] = []
    cursor = 0
    for start, end in line.bold_spans:
        if start > cursor:
            segments.append((line.text[cursor:start], False))
        segments.append((line.text[start:end], True))
        cursor = max(cursor, end)
    if cursor < len(line.text):
        segments.append((line.text[cursor:], False))
    return segments or [(line.text, False)]


def _render_page(
    page_lines: Sequence[_Line],
    song: _Song,
    page_number: int,
    total_pages: int,
    options: PdfOptions,
) -> bytes:
    page_width, page_height = options.page_dimensions()
    font_size = song.font_size
    char_width = _CHAR_WIDTH_RATIO * font_size
    ops: list[bytes] = [b"0 g"]  # preto

    y = page_height - options.margin
    for line in page_lines:
        scale = _TITLE_SCALE if line.is_title else 1.0
        size = font_size * scale
        y -= size  # baseline
        x = options.margin
        for segment, bold in _segments(line):
            if segment.strip():
                font = b"F2" if bold else b"F1"
                ops.append(
                    b"BT /%s %.2f Tf 1 0 0 1 %.2f %.2f Tm (%s) Tj ET"
                    % (font, size, x, y, _escape_pdf_text(segment))
                )
            x += len(segment) * char_width * scale
        y -= font_size * scale * (options.line_spacing - 1.0)

    if options.footer:
        footer_size = max(8.0, font_size * 0.65)
        footer_y = options.margin * 0.55
        label = song.footer_label
        page_label = f"página {page_number} de {total_pages}"
        ops.append(
            b"BT /F1 %.2f Tf 1 0 0 1 %.2f %.2f Tm (%s) Tj ET"
            % (footer_size, options.margin, footer_y, _escape_pdf_text(label))
        )
        page_label_width = len(page_label) * _CHAR_WIDTH_RATIO * footer_size
        ops.append(
            b"BT /F1 %.2f Tf 1 0 0 1 %.2f %.2f Tm (%s) Tj ET"
            % (
                footer_size,
                page_width - options.margin - page_label_width,
                footer_y,
                _escape_pdf_text(page_label),
            )
        )
    return b"\n".join(ops)


def _assemble_pdf(
    page_streams: Sequence[bytes],
    options: PdfOptions,
    title: str,
) -> bytes:
    page_width, page_height = options.page_dimensions()
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)  # número do objeto (1-based)

    catalog_id = 1
    pages_id = 2
    font_id = 3
    font_bold_id = 4
    objects.extend([b"", b"", b"", b""])  # placeholders, preenchidos no fim
    page_ids: list[int] = []
    for stream in page_streams:
        compressed = zlib.compress(stream)
        content_id = add(
            b"<< /Length %d /Filter /FlateDecode >>\nstream\n%s\nendstream"
            % (len(compressed), compressed)
        )
        page_id = add(
            b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %.2f %.2f] "
            b"/Resources << /Font << /F1 %d 0 R /F2 %d 0 R >> >> "
            b"/Contents %d 0 R >>"
            % (pages_id, page_width, page_height, font_id, font_bold_id, content_id)
        )
        page_ids.append(page_id)
    info_id = add(
        b"<< /Title (%s) /Producer (TabFlow) >>" % _escape_pdf_text(title)
    )

    objects[catalog_id - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id
    kids = b" ".join(b"%d 0 R" % page_id for page_id in page_ids)
    objects[pages_id - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
        kids,
        len(page_ids),
    )
    objects[font_id - 1] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier "
        b"/Encoding /WinAnsiEncoding >>"
    )
    objects[font_bold_id - 1] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier-Bold "
        b"/Encoding /WinAnsiEncoding >>"
    )

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref_start = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1)
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += (
        b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\n"
        b"startxref\n%d\n%%%%EOF\n"
        % (len(objects) + 1, catalog_id, info_id, xref_start)
    )
    return bytes(out)


def _prepare_song(document: Any, footer_label: str | None, options: PdfOptions) -> _Song:
    lines = _lines_from_document(document, options)
    page_width, _ = options.page_dimensions()
    usable_width = page_width - 2 * options.margin
    if footer_label is None:
        title_range = getattr(document, "title_range", None)
        footer_label = (
            document.text[title_range.start : title_range.end] if title_range else "TabFlow"
        )
    return _Song(
        lines=lines,
        footer_label=footer_label,
        font_size=_fit_font_size(lines, usable_width, options),
    )


def render_pdf(
    document: "BuiltDocument",
    *,
    footer_label: str | None = None,
    options: PdfOptions | None = None,
) -> bytes:
    """PDF de uma música a partir do ``BuiltDocument`` do doc_builder."""
    return render_pdf_multi([document], footer_labels=[footer_label], options=options)


def render_pdf_multi(
    documents: Iterable["BuiltDocument"],
    *,
    footer_labels: Iterable[str | None] | None = None,
    options: PdfOptions | None = None,
) -> bytes:
    """PDF com várias músicas (setlist): cada uma começa em página nova."""
    options = options or PdfOptions()
    documents = list(documents)
    if not documents:
        raise ValueError("Nenhum documento para exportar.")
    labels = list(footer_labels) if footer_labels is not None else [None] * len(documents)
    if len(labels) != len(documents):
        raise ValueError("footer_labels deve ter um item por documento.")

    _, page_height = options.page_dimensions()
    footer_reserve = options.margin * 0.8 if options.footer else 0.0
    usable_height = page_height - 2 * options.margin - footer_reserve

    songs = [_prepare_song(doc, label, options) for doc, label in zip(documents, labels)]
    paginated = [(song, _paginate(song, usable_height, options)) for song in songs]
    total_pages = sum(len(pages) for _, pages in paginated)

    streams: list[bytes] = []
    page_number = 0
    for song, pages in paginated:
        for page_lines in pages:
            page_number += 1
            streams.append(
                _render_page(page_lines, song, page_number, total_pages, options)
            )
    title = songs[0].footer_label if len(songs) == 1 else "TabFlow — repertório"
    return _assemble_pdf(streams, options, title)
