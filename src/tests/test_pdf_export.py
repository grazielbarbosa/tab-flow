import re
import zlib
from dataclasses import dataclass, field

import pytest

from app.services.pdf_export import PdfOptions, render_pdf, render_pdf_multi


@dataclass(frozen=True)
class BoldRange:
    start: int
    end: int


@dataclass(frozen=True)
class FakeDocument:
    """Espelha o BuiltDocument do doc_builder sem depender dele."""

    text: str
    bold_ranges: tuple = field(default_factory=tuple)
    title_range: BoldRange | None = None
    font_family: str = "Roboto Mono"


def make_document(body_lines=(), title="Artista Exemplo - Canção de Teste"):
    lines = [title, "Tom: G", ""]
    lines.extend(body_lines)
    text = "\n".join(lines) + "\n"
    bold = []
    offset = 0
    for line in lines:
        for match in re.finditer(r"\b(G|C9|Em7|D|Am7)\b", line):
            if line.strip() and all(
                token in {"G", "C9", "Em7", "D", "Am7"} for token in line.split()
            ):
                bold.append(BoldRange(offset + match.start(), offset + match.end()))
        offset += len(line) + 1
    return FakeDocument(
        text=text,
        bold_ranges=tuple(bold),
        title_range=BoldRange(0, len(title)),
    )


def page_count(pdf: bytes) -> int:
    match = re.search(rb"/Type /Pages /Kids \[[^\]]*\] /Count (\d+)", pdf)
    assert match, "árvore de páginas não encontrada"
    return int(match.group(1))


def content_streams(pdf: bytes) -> list[bytes]:
    streams = []
    for match in re.finditer(rb"stream\n(.*?)\nendstream", pdf, re.DOTALL):
        streams.append(zlib.decompress(match.group(1)))
    return streams


def test_pdf_valido_com_texto_extraivel():
    doc = make_document(["[Refrão]", "G        C9", "Linha inventada de teste"])
    pdf = render_pdf(doc)
    assert pdf.startswith(b"%PDF-")
    assert pdf.rstrip().endswith(b"%%EOF")
    assert page_count(pdf) == 1
    content = b"\n".join(content_streams(pdf))
    # Título, acorde e letra aparecem como texto (extraível), em WinAnsi.
    assert "Artista Exemplo - Canção de Teste".encode("cp1252") in content
    assert b"(G)" in content
    assert b"(C9)" in content
    assert "Linha inventada de teste".encode("cp1252") in content
    # Rodapé com artista-música e paginação.
    assert "página 1 de 1".encode("cp1252") in content


def test_acordes_e_titulo_em_negrito():
    doc = make_document(["[Refrão]", "G        C9", "Linha inventada"])
    content = b"\n".join(content_streams(render_pdf(doc)))
    # F2 = Courier-Bold; acorde e cabeçalho de seção desenhados com ela.
    assert re.search(rb"/F2 [\d.]+ Tf[^)]*\(G\) Tj", content)
    assert re.search(rb"/F2 [\d.]+ Tf[^)]*\(\[Refr", content)
    # Letra vai na fonte normal.
    assert re.search(rb"/F1 [\d.]+ Tf[^)]*\(Linha inventada\) Tj", content)


def test_documento_longo_quebra_em_varias_paginas():
    body = []
    for i in range(60):
        body += [f"[Parte {i}]", "G        C9", f"Linha inventada número {i}", ""]
    pdf = render_pdf(make_document(body))
    assert page_count(pdf) > 1
    total = page_count(pdf)
    content = b"\n".join(content_streams(pdf))
    assert f"página {total} de {total}".encode("cp1252") in content


def test_cabecalho_de_secao_nao_fica_orfao_no_fim_da_pagina():
    # Com as opções padrão cabem 34 linhas após o cabeçalho na 1ª página;
    # 33 linhas de enchimento deixam [Refrão] como última linha possível.
    body = [f"linha de enchimento {i}" for i in range(33)]
    body += ["[Refrão]", "G", "letra do refrão"]
    pdf = render_pdf(make_document(body))
    streams = content_streams(pdf)
    assert len(streams) == 2
    # O cabeçalho não ficou órfão no fim da 1ª página: foi junto com a letra.
    assert b"[Refr" not in streams[0]
    assert b"[Refr" in streams[1]
    assert "letra do refrão".encode("cp1252") in streams[1]


def test_sem_cifra_so_cabecalho_e_tablatura():
    doc = make_document(["[Tablatura]", "e|-03-|", "B|-00-|"])
    pdf = render_pdf(doc)
    assert page_count(pdf) == 1
    assert b"e|-03-|" in b"\n".join(content_streams(pdf))


def test_documento_vazio_gera_uma_pagina():
    pdf = render_pdf(FakeDocument(text=""))
    assert pdf.startswith(b"%PDF-")
    assert page_count(pdf) == 1


def test_linha_longa_encolhe_a_fonte_para_caber():
    longa = "G" + " " * 88 + "C9"  # 92 colunas
    doc = make_document([longa, "letra"])
    content = b"\n".join(content_streams(render_pdf(doc)))
    sizes = [float(s) for s in re.findall(rb"/F[12] ([\d.]+) Tf", content)]
    # Fonte do corpo menor que o alvo de 14 para a linha caber na página.
    assert min(sizes) < 14


def test_multiplas_musicas_cada_uma_em_pagina_nova():
    doc1 = make_document(["G", "letra um"], title="Artista - Primeira")
    doc2 = make_document(["G", "letra dois"], title="Artista - Segunda")
    pdf = render_pdf_multi([doc1, doc2])
    assert page_count(pdf) == 2
    streams = content_streams(pdf)
    assert b"Primeira" in streams[0] and b"Segunda" not in streams[0]
    assert b"Segunda" in streams[1]
    assert "página 2 de 2".encode("cp1252") in streams[1]


def test_multi_sem_documentos_levanta_erro():
    with pytest.raises(ValueError):
        render_pdf_multi([])


def test_opcoes_invalidas():
    doc = make_document(["G", "letra"])
    with pytest.raises(ValueError):
        render_pdf(doc, options=PdfOptions(page="A3"))
    with pytest.raises(ValueError):
        render_pdf(doc, options=PdfOptions(orientation="diagonal"))


def test_integra_com_doc_builder_real():
    doc_builder = pytest.importorskip("app.services.doc_builder")
    built = doc_builder.build_document(
        artist="Artista Exemplo",
        title="Canção de Teste",
        musical_key="G",
        cifra_sections={
            "sections": [
                {
                    "name": "Refrão",
                    "occurrences": 2,
                    "lines": [
                        {"text": "G        C9", "backing_vocal": False},
                        {"text": "Linha inventada", "backing_vocal": False},
                    ],
                }
            ],
            "sequence": [
                {"name": "Refrão", "section_index": 0, "is_repeat": False},
                {"name": "Refrão", "section_index": 0, "is_repeat": True},
            ],
        },
    )
    pdf = render_pdf(built)
    assert page_count(pdf) == 1
    assert b"(G)" in b"\n".join(content_streams(pdf))
