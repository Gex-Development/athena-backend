import pytest

from athena.ferramentas.chatwoot.modelos import ler
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot
from athena.ferramentas.chatwoot.travas import (
    Alvo,
    TravaChatwoot,
    conferir_alvo,
    conferir_atributos,
    conferir_etiquetas,
    conferir_nota,
)
from tests.chatwoot_falso import CLIENTE, conversa

NUMEROS_RUINS = (float("nan"), float("inf"), 10**5_000, -(10**15))


def alvo(**campos):
    return ler(Alvo, conversa(702, **({"custom_attributes": {}, "labels": []} | campos)))


def motivo_de(conferir, *argumentos):
    try:
        conferir(*argumentos)
    except TravaChatwoot as trava:
        assert CLIENTE not in str(trava)
        return trava.motivo
    return None


@pytest.mark.parametrize(
    ("campos", "motivo"),
    [
        ({"labels": ["ia-sugeriu", "reembolso"]}, None),
        ({"inbox_id": 70}, "caixa_fora_da_lista"),
        ({"account_id": 9}, "caixa_fora_da_lista"),
        ({"labels": ["humano"]}, "conversa_protegida"),
        ({"labels": ["x", " Página Obrigado "]}, "conversa_protegida"),
        ({"labels": ["Time_48H"]}, "conversa_protegida"),
        ({"custom_attributes": {"celula_48h_codigo": "GMT48H"}}, "conversa_protegida"),
    ],
)
def test_so_escreve_na_caixa_da_lista_e_fora_de_conversa_protegida(campos, motivo):
    assert motivo_de(conferir_alvo, alvo(**campos), 1, frozenset({62})) == motivo
    assert motivo_de(conferir_alvo, alvo(), 1, frozenset()) == "caixa_fora_da_lista"


@pytest.mark.parametrize("so_um", [{"custom_attributes": {}}, {"labels": []}])
def test_resposta_sem_o_conjunto_atual_nao_vira_alvo(so_um):
    with pytest.raises(FalhaChatwoot, match="resposta_invalida"):
        ler(Alvo, conversa(702, **so_um))


def test_time_atual_vem_da_conversa_e_o_conteudo_fica_fora_do_repr():
    lido = alvo(meta={"team": {"id": 4, "name": "x"}}, custom_attributes={"segredo": CLIENTE})
    assert (lido.time, alvo().time) == (4, None)
    assert CLIENTE not in repr(lido)


@pytest.mark.parametrize(
    ("etiquetas", "motivo"),
    [
        (["ia-sugeriu", "duplicado"], None),
        (["ia-sugeriu", "HUMANO"], "etiqueta_proibida"),
        (["página-obrigado"], "etiqueta_proibida"),
        (["vip"], "etiqueta_desconhecida"),
        (["IA-Sugeriu"], "etiqueta_desconhecida"),
        *((ruim, "etiqueta_desconhecida") for ruim in (None, "", [None], [["humano"]], {"sms": 1})),
    ],
)
def test_etiquetas(etiquetas, motivo):
    assert motivo_de(conferir_etiquetas, etiquetas) == motivo


@pytest.mark.parametrize(
    ("atributos", "motivo"),
    [
        ({"ia_motivo": "rastreio", "ia_risco": 0.4, "ia_celula": None}, None),
        ({"ia_pedidos": "12345678901, A2KZ8KVJ"}, None),
        ({"order_number": "1"}, "atributo_desconhecido"),
        ({"ia_motivo": "a" * 200, "ia_submotivo": ""}, None),
        ({"ia_motivo": "a" * 201}, "atributo_invalido"),
        *(({"ia_motivo": ruim}, "atributo_invalido") for ruim in (["rastreio"], "a\0", "\ud800")),
        ({"ia_motivo": CLIENTE}, "dado_pessoal"),
        ({"ia_motivo": CLIENTE.replace("@", "＠")}, "dado_pessoal"),
        ({"ia_pedidos": CLIENTE}, "dado_pessoal"),
        ({"ia_submotivo": "2026-11-28", "ia_confianca": 0.12345678901234, "ia_risco": True}, None),
        ({"ia_pedidos": 12345678901}, None),
        ({"ia_motivo": 5511999998888}, "dado_pessoal"),
        ({"ia_motivo": -5511999998888.0}, "dado_pessoal"),
        *(({"ia_risco": n}, "atributo_invalido") for n in NUMEROS_RUINS),
        *((ruim, "atributo_desconhecido") for ruim in (None, "", ["ia_motivo"])),
    ],
)
def test_atributos(atributos, motivo):
    assert motivo_de(conferir_atributos, atributos) == motivo


@pytest.mark.parametrize(
    ("texto", "motivo"),
    [
        ("Sugestão da Athena: responder sobre o rastreio.", None),
        ("🧠 **Classificação Athena**\n\n**💬 Resposta sugerida**\n> Hello\n>\n> Ana", None),
        ("a" * 5_000, None),
        (f"escreva para {CLIENTE}", "dado_pessoal"),
        (f"veja https://x.com/?c={CLIENTE.replace('@', '%40')}", "dado_pessoal"),
        *((ruim, "nota_invalida") for ruim in ("", " \n\u200b\ufe0f", "a" * 5_001, "{% if x %}")),
        *((ruim, "nota_invalida") for ruim in (None, b"oi", "MENTION://t/1", "{{ a.id }}", "\0a")),
        ("a\ud800", "nota_invalida"),
    ],
)
def test_nota(texto, motivo):
    assert motivo_de(conferir_nota, texto) == motivo


@pytest.mark.parametrize(
    "telefone",
    ["11 99999\u20118888", "11\u200b99999\u200b8888", "11999998888", "１１９９９９９８８８８"]
    + ["99999-8888", "555.123.4567", "+55    11    99999    8888", "+33 6 12 34 56 78"]
    + ["11\u00ad99999\u00ad8888", "\u202a11\u202c 9999\u200e9 8888", "+ 33 6 12 34 56 78"]
    + ["06 12 34 56 78", "1 1 9 9 9 9 9 8 8 8 8", "2026-11-28 11/99999/8888"]
    + ["11\ufe0f99999\ufe0f8888", "9\ufe0f\u20e3" * 10, "Tel5593636464", "whatsapp5511987654321"]
    + ["5593636464ok", "5593636464 5593636465", "5593636464 / 5593636465"]
    + ["+55 11 98765-4321 123456", "11 99999-8888 | 11 98888-7777"],
)
def test_telefone_em_qualquer_forma_fica_fora(telefone):
    assert motivo_de(conferir_nota, f"ligue {telefone} hoje") == "dado_pessoal"
    assert motivo_de(conferir_atributos, {"ia_motivo": telefone}) == "dado_pessoal"


@pytest.mark.parametrize(
    "numeros",
    ["28/11/2026 15:30", "2026-11-28 15:30:00", "11/28/2026 - 12/05/2026"]
    + ["5 10 15 20 25", "10 15 20 25 30 35", "1, 2, 3", "R$ 1.234,56", "123456789", "9999-8888"],
)
def test_data_lista_e_valor_nao_sao_telefone(numeros):
    assert motivo_de(conferir_nota, f"veja {numeros}.") is None


def test_rastreio_do_caso_nao_e_telefone_e_os_outros_continuam_sendo():
    so_rastreio = "Rastreio UUS6C16710552397280."
    com_telefone = f"{so_rastreio} Ligue 11 99999-8888."
    do_caso = ["UUS6C16710552397280"]

    assert motivo_de(conferir_nota, so_rastreio) == "dado_pessoal"
    assert motivo_de(conferir_nota, com_telefone, do_caso) == "dado_pessoal"
    assert motivo_de(conferir_nota, so_rastreio, do_caso) is None
    assert motivo_de(conferir_nota, "ligue 5593636464", ["59363646"]) == "dado_pessoal"
