from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from athena.ferramentas import contratos
from athena.ferramentas.contratos import (
    Celula,
    Classificacao,
    Confianca,
    EntradaBuscaPedido,
    EntradaClassificacao,
    EntradaFlood,
    EntradaGravacao,
    EntradaRisco,
    FichaPedido,
    Mensagem,
    Oferta,
    Risco,
)


def ficha(**extra):
    return FichaPedido(
        codigo="A2KZ8KVJ",
        plataforma="buygoods",
        valor_sem_taxas_usd=Decimal("348.00"),
        valor_cobrado_usd=Decimal("364.66"),
        desfecho="sem_estorno",
        **extra,
    )


def test_motivo_so_vem_com_confianca_alta():
    assert Classificacao(motivo="rastreio", confianca="alta", versao_catalogo="v3.4").motivo
    palpite = Classificacao(
        motivo=None, provavel="rastreio", confianca="a_confirmar", versao_catalogo="v3.4"
    )
    assert palpite.provavel == "rastreio"
    with pytest.raises(ValidationError, match="motivo só vai preenchido"):
        Classificacao(motivo="rastreio", confianca=Confianca.A_CONFIRMAR, versao_catalogo="v3.4")


def test_busca_de_pedido_exige_alguma_chave():
    assert EntradaBuscaPedido(codigo="A2KZ8KVJ").codigo == "A2KZ8KVJ"
    with pytest.raises(ValidationError, match="informe e-mail, telefone, código ou as falas"):
        EntradaBuscaPedido()
    with pytest.raises(ValidationError, match="informe e-mail"):
        EntradaBuscaPedido(email=" ", telefone="", codigo=" ")


def test_ficha_separa_valor_sem_taxas_do_cobrado():
    pedido = ficha()

    assert pedido.valor_sem_taxas_usd < pedido.valor_cobrado_usd
    with pytest.raises(ValidationError):
        FichaPedido(codigo="X", plataforma="buygoods", valor_cobrado_usd=1, desfecho="sem_estorno")


def test_oferta_tem_teto_de_30_por_cento():
    assert Oferta(percentual=Decimal("0.05"), valor_usd=Decimal("17.40"), base_usd=Decimal("348"))
    with pytest.raises(ValidationError):
        Oferta(percentual=Decimal("0.31"), valor_usd=Decimal("1"), base_usd=Decimal("1"))


def test_risco_e_classificacao_validam_faixas():
    classificacao = Classificacao(motivo="cancelamento", confianca="alta", versao_catalogo="v3.4")
    entrada = EntradaRisco(
        classificacao=classificacao, ficha=ficha(), irritacao=4, mensagens_ultima_hora=2
    )

    assert Risco(score=0.8, prioridade="P1", celula=Celula.RETENCAO).celula == "retencao"
    assert entrada.irritacao == 4
    with pytest.raises(ValidationError):
        EntradaRisco(classificacao=classificacao, irritacao=6, mensagens_ultima_hora=0)
    with pytest.raises(ValidationError):
        Risco(score=1.2, prioridade="P0", celula="sac")


def test_entradas_de_flood_classificacao_e_gravacao():
    mensagem = Mensagem(conversa_id=1, contato_id=2, texto="oi", recebida_em=datetime.now(UTC))

    assert EntradaFlood(mensagem=mensagem).mensagem.contato_id == 2
    assert "contato_id=2" in repr(EntradaFlood(mensagem=mensagem))
    assert EntradaGravacao(conversa_id=1, atributos={"ia_motivo": "rastreio"}).atributos
    for ruim in (0, 2**63, True, "7", 7.0):
        with pytest.raises(ValidationError):
            EntradaGravacao(conversa_id=1, mensagem_id=ruim)


FALA = {"autor": "cliente", "em_utc": "2026-11-27T12:00:00-03:00", "texto": "oi"}
BASE = {"conversa_id": 1, "canal": "sms", "falas": [FALA]}


def test_classificacao_recebe_quem_falou_quando_o_canal_e_o_pedido():
    resumo = {"identified": True, "orders": [{"total": 348.5, "items": ["a", None]}]}
    entrada = EntradaClassificacao(**BASE, produto="Alpha", resumo_pedido=resumo)

    assert (entrada.canal, entrada.falas[0].autor) == ("sms", "cliente")
    assert entrada.falas[0].em_utc.isoformat() == "2026-11-27T15:00:00+00:00"
    assert (entrada.produto, entrada.resumo_pedido) == ("Alpha", resumo)
    assert EntradaClassificacao.model_validate_json(entrada.model_dump_json()) == entrada


@pytest.mark.parametrize(
    "troca",
    [
        {"falas": []},
        {"falas": [FALA | {"autor": "Cliente"}]},
        {"falas": [FALA | {"em_utc": "2026-11-27T12:00:00"}]},
        {"falas": [FALA | {"em_utc": "0001-01-01T00:00:00+14:00"}]},
        {"canal": "fax"},
        {"resumo_pedido": {"valor": Decimal("1")}},
        {"resumo_pedido": {"valor": [float("nan")]}},
    ],
)
def test_classificacao_recusa_entrada_invalida(troca):
    with pytest.raises(ValidationError):
        EntradaClassificacao(**BASE | troca)


@pytest.mark.parametrize("numero", ["NaN", "Infinity", "-Infinity", "1e400"])
def test_resumo_em_json_recusa_numero_nao_finito(numero):
    entrada = EntradaClassificacao(**BASE, resumo_pedido={"v": [7531]})
    with pytest.raises(ValidationError, match="resumo_pedido"):
        EntradaClassificacao.model_validate_json(entrada.model_dump_json().replace("7531", numero))


def test_so_contrato_sem_dado_do_cliente_fica_fora_da_base():
    diretas = [c.__name__ for c in BaseModel.__subclasses__() if c.__module__ == contratos.__name__]

    assert sorted(diretas) == ["Modelo", "Oferta", "Risco", "SaidaFlood"]


SEGREDO = "segredo-inventado"
TIPOS = {"falas": "list_type", "autor": "literal_error", "celula": "enum", "aprovada": "bool_type"}
COM_SEGREDO = [
    (contratos.Mensagem, {"texto": SEGREDO, "conversa_id": 1, "contato_id": 2}, "texto"),
    (contratos.Fala, {"texto": SEGREDO, "em_utc": "2026-11-27T12:00:00Z"}, "autor"),
    (contratos.EntradaClassificacao, {"resumo_pedido": {"x": SEGREDO}, "canal": "sms"}, "falas"),
    (EntradaBuscaPedido, dict.fromkeys(("email", "telefone", "codigo"), SEGREDO), "codigo"),
    (contratos.PedidoEncontrado, {"codigo": SEGREDO, "codigos_do_grupo": [SEGREDO]}, "produto"),
    (contratos.FichaPedido, {"codigo": SEGREDO}, "plataforma"),
    (contratos.EntradaFicha, {"codigo": SEGREDO}, "plataforma"),
    (contratos.EntradaRastreio, {"codigo": SEGREDO, "plataforma": "x"}, "codigo"),
    (contratos.Rastreio, {"codigo_rastreio": SEGREDO}, "status"),
    (contratos.EntradaConhecimento, {"pergunta": SEGREDO}, "motivo"),
    (contratos.EntradaChecagem, {"texto": SEGREDO}, "texto"),
    (contratos.SaidaChecagem, {"problemas": [SEGREDO]}, "aprovada"),
    (contratos.EntradaGravacao, {"atributos": {"a": SEGREDO}, "nota_privada": SEGREDO}, "celula"),
]


@pytest.mark.parametrize(("modelo", "dados", "campo"), COM_SEGREDO)
def test_texto_do_cliente_nao_aparece_em_repr_nem_em_erro(modelo, dados, campo):
    montado = modelo.model_construct(**dados)
    assert SEGREDO not in repr(montado) + str(montado)
    with pytest.raises(ValidationError) as falha:
        modelo.model_validate(dados | {campo: {"invalido": SEGREDO}})
    erros = falha.value.errors()
    assert {e["loc"][0]: e["type"] for e in erros}[campo] == TIPOS.get(campo, "string_type")
    assert SEGREDO not in str(falha.value) + repr(falha.value) + falha.value.json() + repr(erros)


@pytest.mark.parametrize("modelo", [contratos.Fala, EntradaFlood, EntradaBuscaPedido])
def test_lista_de_contratos_tambem_esconde_o_texto(modelo):
    with pytest.raises(ValidationError) as falha:
        TypeAdapter(list[modelo]).validate_python([SEGREDO, {"mensagem": {"texto": SEGREDO}}])
    assert SEGREDO not in str(falha.value) + falha.value.json()


def test_json_quebrado_nao_mostra_o_texto():
    with pytest.raises(ValidationError) as falha:
        contratos.Fala.model_validate_json(f'{{"texto": "{SEGREDO}')

    assert SEGREDO not in str(falha.value) + repr(falha.value)
