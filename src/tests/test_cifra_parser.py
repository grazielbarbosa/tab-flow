from app.services.cifra_parser import parse_cifra_body

REFRAO = """[Refrão]
C9                   G
Refrão inventado de teste
Am7                  D
Cantando junto outra vez"""

ESTROFE_1 = """[Primeira Parte]
G                    C9
Primeira linha inventada aqui
Em7                  D
Segunda linha para alinhar"""

ESTROFE_2 = """[Segunda Parte]
G                    C9
Outra linha bem diferente
Em7                  D
Fechando a ideia da estrofe"""


def test_refrao_repetido_vira_marcacao():
    parsed = parse_cifra_body(f"{ESTROFE_1}\n\n{REFRAO}\n\n{ESTROFE_2}\n\n{REFRAO}")
    assert [s.name for s in parsed.sections] == ["Primeira Parte", "Refrão", "Segunda Parte"]
    assert parsed.sections[1].occurrences == 2
    assert [(i.name, i.is_repeat) for i in parsed.sequence] == [
        ("Primeira Parte", False),
        ("Refrão", False),
        ("Segunda Parte", False),
        ("Refrão", True),
    ]
    rendered = parsed.render()
    assert rendered.count("Refrão inventado de teste") == 1
    assert rendered.endswith("[Refrão]")


def test_estrofes_iguais_sem_tag_deduplicam_como_refrao():
    bloco = "G          C9\nLinha igual sem marcação"
    parsed = parse_cifra_body(f"{bloco}\n\n{ESTROFE_1}\n\n{bloco}")
    assert parsed.sections[0].name == "Refrão"
    assert parsed.sections[0].occurrences == 2
    assert parsed.sequence[-1].is_repeat


def test_variacao_de_acorde_quebra_igualdade():
    variacao = REFRAO.replace("Am7", "Am7(9)")
    parsed = parse_cifra_body(f"{REFRAO}\n\n{variacao}")
    assert len(parsed.sections) == 2
    assert [s.name for s in parsed.sections] == ["Refrão", "Refrão 2"]
    assert not any(item.is_repeat for item in parsed.sequence)


def test_nome_usa_tag_mais_frequente():
    com_outra_tag = REFRAO.replace("[Refrão]", "[Coro]")
    parsed = parse_cifra_body(f"{com_outra_tag}\n\n{REFRAO}\n\n{REFRAO}")
    assert len(parsed.sections) == 1
    assert parsed.sections[0].name == "Refrão"
    assert parsed.sections[0].occurrences == 3


def test_backing_vocal_entre_parenteses():
    corpo = """[Primeira Parte]
G                    C9
Linha principal inventada
(vem cantar comigo)
Em7                  D
Outra linha principal"""
    parsed = parse_cifra_body(corpo)
    lines = parsed.sections[0].lines
    assert [line.backing_vocal for line in lines] == [False, False, True, False, False]
    assert lines[2].text == "(vem cantar comigo)"


def test_secoes_sem_tag_viram_estrofes_numeradas():
    corpo = "G          C9\nPrimeira estrofe solta\n\nEm7        D\nSegunda estrofe solta"
    parsed = parse_cifra_body(corpo)
    assert [s.name for s in parsed.sections] == ["Estrofe 1", "Estrofe 2"]


def test_preserva_alinhamento_original():
    parsed = parse_cifra_body(ESTROFE_1)
    assert parsed.sections[0].text_lines[0] == "G                    C9"
    assert parsed.sections[0].text_lines[0].index("C9") == 21


def test_intro_com_acordes_na_mesma_linha_da_tag():
    corpo = "[Intro] G  C9  G  D\n\n" + ESTROFE_1
    parsed = parse_cifra_body(corpo)
    assert parsed.sections[0].name == "Intro"
    assert parsed.sections[0].text_lines == ["G  C9  G  D"]


def test_diferenca_so_de_espacos_e_caixa_ainda_e_repeticao():
    espacado = REFRAO.replace("C9                   G", "c9        g")
    parsed = parse_cifra_body(f"{REFRAO}\n\n{espacado}")
    assert len(parsed.sections) == 1
    assert parsed.sections[0].occurrences == 2


def test_linha_em_branco_no_meio_da_secao_com_tag_e_continuacao():
    corpo = ESTROFE_1 + "\n\nEm7                  D\nContinuação da mesma seção\n\n" + REFRAO
    parsed = parse_cifra_body(corpo)
    assert [s.name for s in parsed.sections] == ["Primeira Parte", "Refrão"]
    assert "Continuação da mesma seção" in parsed.sections[0].text_lines


def test_corpo_vazio():
    parsed = parse_cifra_body("\n\n")
    assert parsed.sections == ()
    assert parsed.sequence == ()
    assert parsed.render() == ""
