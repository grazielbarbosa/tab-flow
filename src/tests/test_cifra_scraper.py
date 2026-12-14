from pathlib import Path

import pytest

from app.services.cifra_scraper import (
    CifraScraperError,
    parse_cifra_html,
    validate_cifra_url,
)

FIXTURE = Path(__file__).parent / "fixtures" / "cifraclub_pagina.html"


def test_parse_extrai_metadados_e_corpo():
    cifra = parse_cifra_html(FIXTURE.read_text(encoding="utf-8"))
    assert cifra.title == "Canção de Teste"
    assert cifra.artist == "Artista Exemplo"
    assert cifra.key == "G"
    assert cifra.lines[0] == "[Intro] G  C9  G  D"
    assert "[Refrão]" in cifra.lines


def test_parse_preserva_alinhamento_e_posicao_dos_acordes():
    cifra = parse_cifra_html(FIXTURE.read_text(encoding="utf-8"))
    linha_acordes = next(line for line in cifra.lines if line.startswith("G ") and "C9" in line)
    assert linha_acordes.index("C9") == 21
    spans = {(c.chord, c.line) for c in cifra.chords}
    assert ("G", 0) in spans
    for span in cifra.chords:
        assert cifra.lines[span.line][span.start : span.end] == span.chord


def test_parse_sem_pre_levanta_erro():
    with pytest.raises(CifraScraperError):
        parse_cifra_html("<html><body><h1>Sem cifra</h1></body></html>")


@pytest.mark.parametrize(
    "url",
    [
        "http://www.cifraclub.com.br/artista/musica/",
        "https://example.com/artista/musica/",
        "https://www.cifraclub.com.br/artista/",
    ],
)
def test_validate_url_rejeita_invalidas(url):
    with pytest.raises(CifraScraperError):
        validate_cifra_url(url)


def test_validate_url_aceita_pagina_de_musica():
    url = "https://www.cifraclub.com.br/laura-souguellis/em-teus-bracos/shgjzgh.html"
    assert validate_cifra_url(url) == url


def test_parse_aceita_acordes_em_link():
    # Na página real os acordes são nós inline clicáveis; a tag pode variar.
    html = FIXTURE.read_text(encoding="utf-8").replace("<b>", '<a href="#">').replace("</b>", "</a>")
    cifra = parse_cifra_html(html)
    assert len(cifra.chords) == 12
    assert cifra.key == "G"
