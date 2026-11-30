from datetime import timedelta

import pytest
from pydantic import ValidationError

from athena.ferramentas.contratos import (
    EntradaBuscaPedido,
    Fala,
    PedidoEncontrado,
    SaidaBuscaPedido,
)
from athena.ferramentas.pedidos import lake_buscar_pedido, sem_vinculo
from athena.ia.estruturado import Uso
from athena.ia.openrouter import ErroModelo
from athena.identificacao.extracao import Candidatos
from athena.identificacao.identificar import Vinculo
from athena.identificacao.pedidos import Item
from tests.lake_falso import T0, LakeFalso, grupo

ANA, BIA, TELEFONE = "ana@exemplo.com", "bia@exemplo.com", "5551234567"
AGORA = T0 + timedelta(days=3)


def fala(texto="quero ajuda", autor="cliente", dia=0):
    return Fala(autor=autor, em_utc=T0 + timedelta(days=dia), texto=texto)


def buscar(*grupos, perguntar=sem_vinculo, extrair=None, **chaves):
    lake = LakeFalso(*grupos)
    return lake_buscar_pedido(EntradaBuscaPedido(**chaves), lake, AGORA, perguntar, extrair)


def resumo(saida):
    return [(p.codigo, p.como_achou, p.permite_automatico) for p in saida.pedidos]


@pytest.mark.parametrize("chave", [{"email": " ANA@exemplo.com"}, {"telefone": "+1 555 123-4567"}])
def test_acha_por_email_ou_telefone_e_pode_ir_ao_automatico(chave):
    saida = buscar(grupo("AAAA1111", ANA, telefone=TELEFONE), **chave)

    assert saida.status == "encontrado"
    assert resumo(saida) == [("AAAA1111", "contato", True)]
    pedido = saida.pedidos[0]
    assert (pedido.plataforma, pedido.produto, pedido.grupo) == (
        "buygoods",
        "produto-x",
        "AAAA1111",
    )
    assert pedido.comprado_em == T0 - timedelta(days=6)


def test_achado_so_pelo_codigo_nao_vai_ao_automatico():
    saida = buscar(grupo("AAAA1111", ANA), codigo="#aaaa1111-B01")

    assert (saida.consultas, resumo(saida)) == (1, [("AAAA1111", "codigo", False)])
    assert saida.model_dump()["pedidos"][0]["permite_automatico"] is False


def test_codigo_de_terceiro_junto_do_contato_continua_marcado():
    saida = buscar(grupo("AAAA1111", ANA, 5), grupo("BBBB2222", BIA), email=ANA, codigo="BBBB2222")

    assert sorted(resumo(saida)) == [
        ("AAAA1111", "contato", True),
        ("BBBB2222", "codigo", False),
    ]


def test_codigo_que_tambem_e_do_contato_pode_ir_ao_automatico():
    saida = buscar(grupo("AAAA1111", ANA), email=ANA, codigo="AAAA1111")

    assert resumo(saida) == [("AAAA1111", "contato", True)]


@pytest.mark.parametrize(
    ("custo", "esperado"), [(0.02, 0.02), (None, None), (float("nan"), None), (-1.0, None)]
)
@pytest.mark.parametrize("email", [ANA, BIA])
def test_extraido_pela_ia_nao_vai_ao_automatico_e_o_custo_sai(email, custo, esperado):
    lidos = Candidatos([], [email], [], Uso("modelo", custo, 1, 1))
    saida = buscar(grupo("AAAA1111", ANA), falas=[fala()], extrair=lambda _: lidos)

    assert resumo(saida) == ([("AAAA1111", "ia", False)] if email == ANA else [])
    assert saida.custo_extracao_usd == esperado


def com_upsell():
    itens = tuple(
        Item(codigo=codigo, tipo=tipo, comprado_em=T0, cobrado_usd="1")
        for codigo, tipo in (("AAAA1111", "front"), ("BBBB2222", "upsell"))
    )
    do_grupo = grupo("AAAA1111", ANA, codigos=("AAAA1111", "BBBB2222"))
    return do_grupo.model_copy(update={"itens": itens})


@pytest.mark.parametrize(
    ("chaves", "codigo", "automatico"),
    [
        ({}, "BBBB2222", True),
        ({"falas": [fala("I want to cancel")]}, "BBBB2222", True),
        ({"falas": [fala("order AAAA1111", "agente"), fala("cancel BBBB2222")]}, "BBBB2222", True),
        ({"codigo": "AAAA1111", "falas": [fala("cancel BBBB2222")]}, "BBBB2222", True),
        ({"codigo": "AAAA1111", "falas": [fala()]}, "AAAA1111", True),
        ({"falas": [fala("cancel AAAA1111 and BBBB2222")]}, "AAAA1111", False),
        ({"falas": [fala("order AAAA1111", "agente"), fala("yes")]}, "AAAA1111", False),
    ],
)
def test_codigo_do_grupo_e_o_que_o_cliente_quer_cancelar(chaves, codigo, automatico):
    [pedido] = buscar(com_upsell(), email=ANA, **chaves).pedidos

    assert (pedido.codigo, pedido.permite_automatico) == (codigo, automatico)
    assert pedido.codigo_incerto is not automatico
    assert pedido.codigos_do_grupo == ["AAAA1111", "BBBB2222"]


def test_busca_sem_fala_nao_chama_a_extracao():
    saida = buscar(email=ANA, extrair=lambda _: pytest.fail("não há texto para extrair"))

    assert (saida.status, saida.custo_extracao_usd) == ("sem_chave", 0.0)


def test_grupo_sem_codigo_usa_o_do_grupo():
    sem_codigo = grupo("G1", ANA).model_copy(update={"codigos": ()})

    assert buscar(sem_codigo, email=ANA).pedidos[0].codigo == "G1"


def test_janela_conta_da_primeira_fala_do_cliente_e_sem_fala_conta_de_agora():
    depois_da_fala = grupo("AAAA1111", ANA, -1)

    falas = [fala(dia=2), fala(), fala(autor="agente", dia=-1)]
    assert buscar(depois_da_fala, email=ANA, falas=falas).status == "sem_grupo_na_janela"
    falas = [fala(dia=2), fala(autor="agente")]
    assert buscar(depois_da_fala, email=ANA, falas=falas).status == "encontrado"
    assert buscar(depois_da_fala, email=ANA).status == "encontrado"


def test_compra_antiga_sai_fora_da_garantia():
    assert buscar(grupo("AAAA1111", ANA, 90), email=ANA).pedidos[0].fora_da_garantia is True


def test_vinculo_perguntado_escolhe_uma_compra_da_janela():
    compras = (grupo("AAAA1111", ANA, 5), grupo("BBBB2222", ANA, 30))

    def perguntar(grupo):
        return Vinculo(float(grupo.id_grupo == "BBBB2222"), 0.01)

    escolhida = buscar(*compras, email=ANA, perguntar=perguntar)
    sem_pergunta = lake_buscar_pedido(EntradaBuscaPedido(email=ANA), LakeFalso(*compras), AGORA)

    assert [p.codigo for p in escolhida.pedidos] == ["BBBB2222"]
    assert escolhida.custo_extracao_usd == pytest.approx(0.02)
    assert len(sem_pergunta.pedidos) == 2
    assert sem_pergunta.custo_extracao_usd == 0.0


def test_fala_so_com_espacos_nao_e_chave_de_busca():
    with pytest.raises(ValidationError, match="informe e-mail"):
        EntradaBuscaPedido(falas=[fala("   "), fala("")])


def test_nao_achou_ambiguo_e_conversa_sem_cliente_tem_status_proprio():
    mesmo_telefone = [
        grupo(e[:3], e, telefone=TELEFONE, clientes_no_telefone=9) for e in (ANA, BIA)
    ]

    assert buscar(email=ANA).status == "sem_chave"
    assert buscar(*mesmo_telefone, telefone=TELEFONE).status == "ambiguo"
    so_agente = buscar(grupo("AAAA1111", ANA), email=ANA, falas=[fala(autor="agente")])
    assert (so_agente.status, so_agente.consultas) == ("sem_chave", 0)


def test_falha_da_extracao_sobe_e_nao_vira_nao_encontrado():
    def extrair(_):
        raise ErroModelo("HTTP 500")

    with pytest.raises(ErroModelo):
        buscar(falas=[fala()], extrair=extrair)


def test_falha_do_lake_sobe_e_nao_vira_nao_encontrado():
    class LakeQuebrado:
        def buscar(self, chaves):
            raise TimeoutError

    with pytest.raises(TimeoutError):
        lake_buscar_pedido(EntradaBuscaPedido(email=ANA), LakeQuebrado(), AGORA)
    with pytest.raises(ValueError, match="fuso"):
        entrada = EntradaBuscaPedido(email=ANA)
        lake_buscar_pedido(entrada, LakeFalso(), AGORA.replace(tzinfo=None))


@pytest.mark.parametrize("status", ["encontrado", "ambiguo", "sem_chave", "sem_grupo_na_janela"])
def test_status_e_lista_de_pedidos_nao_se_contradizem(status):
    pedidos = [] if status == "encontrado" else buscar(grupo("A1", ANA), email=ANA).pedidos

    with pytest.raises(ValidationError, match="encontrado exige pedido"):
        SaidaBuscaPedido(status=status, pedidos=pedidos)


@pytest.mark.parametrize("incerto", [False, True])
def test_pedido_corrigido_com_codigo_certo_pode_ir_ao_automatico(incerto):
    pedido = PedidoEncontrado(
        codigo="A1", codigo_incerto=incerto, grupo="A1", plataforma="x", como_achou="corrigido"
    )

    assert pedido.permite_automatico is not incerto


def test_custo_nao_informado_fica_desconhecido():
    assert SaidaBuscaPedido(status="sem_chave", pedidos=[]).custo_extracao_usd is None


def test_repr_nao_mostra_chave_nem_codigo():
    entrada = EntradaBuscaPedido(email=ANA, telefone=TELEFONE, codigo="AAAA1111", falas=[fala()])
    saida = buscar(grupo("AAAA1111", ANA), email=ANA)

    visivel = repr(entrada) + repr(saida)
    assert all(segredo not in visivel for segredo in (ANA, TELEFONE, "AAAA1111", "quero ajuda"))
