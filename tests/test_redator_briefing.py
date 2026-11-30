import pytest
from briefing_falso import briefing
from pydantic import ValidationError

from athena.redator.briefing import PedidoDoBriefing

SEGREDO = "cliente@exemplo.com"
PEDIDO = PedidoDoBriefing(codigo="A1BZ2C3D", dono="Jose Sample", quantidade=6)
OBRIGATORIOS = ["cliente", "objetivo", "mensagens_do_cliente", "assinatura"]


@pytest.mark.parametrize("vazio", ["", " \n"])
@pytest.mark.parametrize("campo", OBRIGATORIOS)
def test_campo_obrigatorio_nao_aceita_vazio_nem_so_espaco(campo, vazio):
    with pytest.raises(ValidationError) as falha:
        briefing(**{campo: vazio})

    assert [(e["loc"], e["type"]) for e in falha.value.errors()] == [((campo,), "string_too_short")]


@pytest.mark.parametrize(
    ("mudancas", "local"),
    [
        ({"primeiro_contato": SEGREDO}, ("primeiro_contato",)),
        ({"produto_descricao": SEGREDO}, ("produto_descricao",)),
        ({"idioma": SEGREDO}, ("idioma",)),
        ({"canal": SEGREDO}, ("canal",)),
        ({"cliente": {"nome": SEGREDO}}, ("cliente",)),
        ({"pedidos": [{"codigo": " ", "dono": SEGREDO}]}, ("pedidos", 0, "codigo")),
        ({"pedidos": [{"codigo": "A1", "email": SEGREDO}]}, ("pedidos", 0, "email")),
        ({"pedidos": [{"codigo": "A1", "quantidade": SEGREDO}]}, ("pedidos", 0, "quantidade")),
    ],
)
def test_valor_errado_ou_campo_a_mais_e_recusado_sem_mostrar_o_texto(mudancas, local):
    with pytest.raises(ValidationError) as falha:
        briefing(**mudancas)

    erros = falha.value.errors()
    assert [erro["loc"] for erro in erros] == [local]
    for texto in (str(falha.value), repr(falha.value), falha.value.json(), repr(erros)):
        assert SEGREDO not in texto
        assert "Sample" not in texto


@pytest.mark.parametrize("valor", ["NaN", "Infinity"])
def test_valor_do_pedido_precisa_ser_numero_finito(valor):
    with pytest.raises(ValidationError):
        PedidoDoBriefing(codigo="A1BZ2C3D", valor_sem_taxas_usd=valor)


def test_espaco_nas_pontas_sai_e_o_briefing_nao_muda_depois():
    caso = briefing(cliente=" Jose ", pedido_a_cancelar=" ", pedidos=[{"codigo": " A1BZ2C3D\n"}])

    assert (caso.cliente, caso.pedido_a_cancelar) == ("Jose", None)
    assert caso.pedidos == (PedidoDoBriefing(codigo="A1BZ2C3D"),)
    with pytest.raises(ValidationError, match="frozen") as falha:
        caso.cliente = SEGREDO
    assert caso.cliente == "Jose"
    assert falha.value.errors()[0]["loc"] == ("cliente",)
    for texto in (str(falha.value), falha.value.json(), repr(falha.value.errors())):
        assert SEGREDO not in texto


@pytest.mark.parametrize("vazio", ["", " \n"])
def test_campo_opcional_vazio_vira_nulo_qualquer_que_seja_o_tipo(vazio):
    opcionais = PedidoDoBriefing.model_fields.keys() - {"codigo"}
    pedido = {"codigo": "A1BZ2C3D", **dict.fromkeys(opcionais, vazio)}

    caso = briefing(pedidos=[pedido], oferta=vazio, extras=vazio)

    assert caso == briefing(pedidos=[{"codigo": "A1BZ2C3D"}])


def test_repr_nao_mostra_nenhum_dado():
    for modelo in (briefing(pedidos=[PEDIDO]), PEDIDO):
        assert repr(modelo) == f"{type(modelo).__name__}()"
        assert str(modelo) == ""
