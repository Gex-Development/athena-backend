import pytest

from athena.sensor.estado import MAX_CARACTERES, Msg, mascarar, montar


def test_conversa_vai_ate_o_alvo_e_marca_o_alvo():
    mensagens = [
        Msg("cliente", "t1", "quero cancelar"),
        Msg("agente", "t2", "posso ajudar?"),
        Msg("cliente", "t3", "depois"),
    ]

    estado = montar(mensagens, 1, "email")

    assert [m["text"] for m in estado["conversation"]] == ["quero cancelar", "posso ajudar?"]
    assert estado["conversation"][1]["target"] is True
    assert estado["conversation"][1]["from"] == "agent"
    assert "target" not in estado["conversation"][0]
    assert estado["order_summary"] == {"identified": False}


@pytest.mark.parametrize("alvo", [-1, 1])
def test_alvo_fora_da_conversa_e_recusado(alvo):
    with pytest.raises(ValueError, match="alvo"):
        montar([Msg("cliente", "t1", "a")], alvo, "email")


def test_produto_e_resumo_do_pedido_entram_mascarados_e_mantem_a_data():
    resumo = {"amount": 49, "orders": [{"date": "2026-09-01", "note": "ana@exemplo.com A2KZ8KVI"}]}

    estado = montar([], None, "email", "Produto X", resumo)

    assert estado["inbox_product"] == "Produto X"
    assert estado["order_summary"] == {
        "amount": 49,
        "orders": [{"date": "2026-09-01", "note": "[EMAIL] [ORDER]"}],
    }


@pytest.mark.parametrize(
    ("resumo", "esperado"),
    [
        (
            {"[EMAIL] 3": 1, "a@x.com": 2, "b@x.com": 3},
            {"[EMAIL] 3": 1, "[EMAIL]": 2, "[EMAIL] 4": 3},
        ),
        (
            {"a@x.com": 1, "b@x.com": 2, "[EMAIL] 2": 3, "[EMAIL]": 4},
            {"[EMAIL] 1": 1, "[EMAIL] 3": 2, "[EMAIL] 2": 3, "[EMAIL]": 4},
        ),
        ({1: "a", "1": "b"}, {"1 1": "a", "1": "b"}),
    ],
)
def test_chave_mascarada_nunca_toma_o_lugar_de_outra(resumo, esperado):
    assert montar([], None, "email", None, resumo)["order_summary"] == esperado


def test_mascara_email_telefone_e_pedido():
    texto = mascarar("mail ana@exemplo.com phone +1 (555) 123-4567 order A2KZ8KVI and #301372")

    assert texto == "mail [EMAIL] phone [PHONE] order [ORDER] and [ORDER]"


@pytest.mark.parametrize("codigo", ["#AIJZDUEV", "a2kz8kvi", "#a2kz8kvi", "A2KZ8KVI-B001"])
def test_mascara_codigo_com_jogo_da_velha_e_em_minusculas(codigo):
    texto = mascarar(f"pedido {codigo} atrasado, cupom #BLACKFRIDAY AMAZONAS")

    assert texto == "pedido [ORDER] atrasado, cupom #BLACKFRIDAY AMAZONAS"


def test_email_no_limite_do_corte_nao_vaza():
    texto = "x" * (MAX_CARACTERES - 10) + " ana.teste@exemplo.com"

    enviado = montar([Msg("cliente", "t", texto)], 0, "email")["conversation"][0]["text"]

    assert len(enviado) <= MAX_CARACTERES
    assert "ana" not in enviado


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Quero\n\nOn Mon, Sep 1 support wrote:\n> antigo", "Quero"),
        ("Quero\n\nEm seg., 1 de set. suporte escreveu:\nantigo sem marca", "Quero"),
        ("On Mon support wrote:\n> antigo\n\nQuero", "Quero"),
        ("On Mon support wrote:\nantigo sem marca", ""),
        (
            "On Sept 3 I bought it. My doctor wrote: stop",
            "On Sept 3 I bought it. My doctor wrote: stop",
        ),
        ("Em resumo, ele escreveu: nada", "Em resumo, ele escreveu: nada"),
        ("Oi\nOn Mon support wrote:\n> antigo\n\nQuero", "Oi\n\nQuero"),
    ],
)
def test_tira_o_historico_citado_e_mantem_o_que_o_cliente_escreveu(texto, esperado):
    enviado = montar([Msg("cliente", "t", texto)], 0, "email")["conversation"][0]["text"]

    assert enviado == esperado


def test_repr_da_mensagem_nao_mostra_o_texto():
    assert "segredo do cliente" not in repr(Msg("cliente", "t", "segredo do cliente"))
