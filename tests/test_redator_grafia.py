import time

import pytest

from athena.redator.grafia import CERTAS, ate_uma_letra, corrigir_grafia, partes_do_nome

NOME = "Helena Prado"


@pytest.mark.parametrize(
    ("escrito", "certo"),
    [
        ("This is Helna Prado, I'm on it.", "This is Helena Prado, I'm on it."),
        ("I\u2019m Helna Prado.", "I\u2019m Helena Prado."),
        ("Aqui é a Helena Prdao.", "Aqui é a Helena Prado."),
        ("Sou a Helenna Pradoo.", "Sou a Helena Prado."),
        ("Me chamo Helena Prada e vou ajudar.", "Me chamo Helena Prado e vou ajudar."),
        ("Thanks,\nHelna Pado\nTeam", "Thanks,\nHelena Prado\nTeam"),
        ("Helna Prado!", "Helena Prado!"),
        ("Sou a Helna do Pradoo.", "Sou a Helena do Prado."),
        ("Helna Prado | Vita Product Specialist", "Helena Prado | Vita Product Specialist"),
    ],
)
def test_nome_de_quem_assina_volta_ao_certo(escrito, certo):
    assert corrigir_grafia(escrito, NOME) == certo


@pytest.mark.parametrize(
    "texto",
    [
        "Hi Helen,\n\nThis is Helena Prado.",
        "Helen Prada from billing will call you.",
        "The analyst Helene Prado wrote to you.",
        "This is Marina Prado.",
        "This is Helna.",
        "This is Helna Prado-Lima, or Helna Prado's team.",
        "This is Helna Prado's team.",
        "Quem casou a Helna Prado foi ele.",
        "Helna Prado and the team | Support",
    ],
)
def test_nome_parecido_de_outra_pessoa_ou_fora_da_apresentacao_fica(texto):
    assert corrigir_grafia(texto, NOME) == texto


def test_sem_sobrenome_o_nome_nunca_e_corrigido():
    assert corrigir_grafia("My name is Helna Prado", "Helena") == "My name is Helna Prado"


def test_nome_de_quem_assina_igual_a_palavra_da_lista_fica():
    texto = "This is Ana Thierr, not thier adress."

    assert corrigir_grafia(texto, "Ana Thier") == "This is Ana Thier, not their address."


def test_palavra_errada_volta_a_grafia_certa_com_a_mesma_caixa():
    texto = "Subjet: your ADRESS. Every mesage shiped imediately, says the senor analyst."

    assert corrigir_grafia(texto, NOME) == (
        "Subject: your ADDRESS. Every message shipped immediately, says the senior analyst."
    )
    assert corrigir_grafia("Asunto: seu enderesso", NOME) == "Assunto: seu endereço"


@pytest.mark.parametrize(
    "texto",
    [
        "See https://exemplo.com/adress/shiped?mesage=1 today.",
        "Write to wich.adress@exemplo.com please.",
        "wich\u200b.adress@exemplo.com, adress\uff20exemplo\uff0ecom, https://exemplo.com/it's-adress",
        "I am Helna Prado\uff20exemplo\uff0ecom",
        "my_adress, @adress, adress.uk, 2adress, https://exemplo.com/senor analyst",
        "Track at shiping-status.us, adress-store.de or my-realy-vita.co.us now",
        "I am Helna pradoo@exemplo.com",
        "Helna Pradoo.com/ajuda",
        "Helna www.prado.com",
        "Senor Lopez, suporte, acessar, comunicado e possível.",
        "Best regards,\nHelena Prado\nCustomer Success Team",
        "",
    ],
)
def test_link_email_e_texto_certo_ficam_como_estao(texto):
    assert corrigir_grafia(texto, NOME) == texto


@pytest.mark.parametrize(
    "trecho", ["adress ", "adress-", "I am Helna Prado a.com ", "\nHelna Prado"]
)
def test_texto_enorme_nao_trava(trecho):
    inicio = time.perf_counter()
    corrigir_grafia(trecho * 5_000, NOME)

    assert time.perf_counter() - inicio < 5


def test_corrigir_duas_vezes_da_o_mesmo_texto():
    uma_vez = corrigir_grafia("I am Helna Prado. Wich adress?", NOME)

    assert corrigir_grafia(uma_vez, NOME) == uma_vez
    assert not set(CERTAS) & set(CERTAS.values())


@pytest.mark.parametrize(
    ("escrita", "perto"),
    [
        ("Prado", True),
        ("prdo", True),
        ("Pradoo", True),
        ("Prada", True),
        ("Pardo", True),
        ("Prates", False),
        ("Pr", False),
    ],
)
def test_distancia_de_uma_letra(escrita, perto):
    assert ate_uma_letra(escrita, "Prado") is perto


@pytest.mark.parametrize(
    ("nome", "partes"),
    [("Ana de Souza", ["Ana", "Souza"]), ("Lia dos Reis", ["Lia", "Reis"]), ("  ", [])],
)
def test_partes_do_nome_ignoram_ligacoes(nome, partes):
    assert partes_do_nome(nome) == partes
