from functools import partial
from unittest.mock import Mock

import pytest

from athena.ia.estruturado import Uso
from athena.identificacao.chaves import hash_do_telefone
from athena.identificacao.extracao import Candidatos, Identificadores, candidatos
from athena.identificacao.identificar import Conversa, Vinculo, identificar
from athena.identificacao.pedidos import Chaves
from athena.identificacao.resolucao import Contato
from athena.sensor.estado import Msg
from tests.lake_falso import T0, LakeFalso, grupo

ANA, BIA, TELEFONE = "ana@exemplo.com", "bia@exemplo.com", "5551234567"
CONTATO, NINGUEM = (Contato(ANA),), (Contato("x@exemplo.com"),)
DA_ANA, DA_BIA = grupo("AAAA1111", ANA), grupo("BBBB2222", BIA)
USO = Uso("modelo", 0.01, 10, 5)
NAO_CHAMAR = partial(pytest.fail, "não era para chamar o modelo")
FALHAR, NUMEROS = Mock(side_effect=TimeoutError), range(1000, 1090)
CAMPO = f"#aaaa1111-B01|BB_11,CC-11;DDDD1/EEEE1 REEMBOLSO x@y1.com A123 {'A1' * 20} {'A1' * 20}1"
DO_CAMPO = {"AAAA1111", "BB_11", "CC-11", "DDDD1", "EEEE1", "A1" * 20}
REPETIDO = [grupo("AAAA1111", ANA, codigos=("DUPL11",)), grupo("B2", BIA, codigos=("DUPL11",))]


def lidos(pedidos=(), emails=(), telefones=()):
    return lambda _: Candidatos(list(pedidos), list(emails), list(telefones), USO)


def rodar(lake, texto="quero ajuda", contatos=CONTATO, campo=(), extrair=None, vinculo=0.0):
    perguntar = Mock(return_value=Vinculo(vinculo, 0.5))
    conversa = Conversa([Msg("cliente", "t", texto)], T0, contatos, campo)
    return identificar(conversa, lake, perguntar, extrair)


def resumo(resultado):
    return [(p.grupo.id_grupo, p.regra, p.como_achou) for p in resultado.pedidos]


def com_telefone(*emails, quantos):
    return [grupo(f"{e[:3]}11111", e, 6, TELEFONE, quantos) for e in emails]


@pytest.mark.parametrize(("texto", "campo"), [("order 301372", ()), ("oi", ("301372",))])
def test_contato_acha_em_uma_consulta_sem_modelo_e_marca_o_citado(texto, campo):
    resultado = rodar(LakeFalso(grupo("301372", ANA)), texto, CONTATO, campo, NAO_CHAMAR)
    assert (resultado.status, resultado.consultas, resultado.uso) == ("encontrado", 1, None)
    assert resumo(resultado) == [("301372", "citado", "contato")]


def test_so_mensagem_do_agente_nao_consulta_e_sem_mensagem_usa_o_contato():
    lake = LakeFalso(DA_ANA)
    so_agente = identificar(Conversa([Msg("agente", "t", "oi")], T0, CONTATO), lake, NAO_CHAMAR)
    assert (so_agente.status, so_agente.consultas, lake.pedidos) == ("sem_chave", 0, [])
    sem_mensagem = identificar(Conversa([], T0, NINGUEM), lake, NAO_CHAMAR, NAO_CHAMAR)
    assert (sem_mensagem.status, len(lake.pedidos)) == ("sem_chave", 1)


@pytest.mark.parametrize(
    ("texto", "campo"), [("aaaa1111 AAAA1111-B01", ()), ("oi", (CAMPO,)), ("oi", CAMPO)]
)
def test_codigo_escrito_ou_do_campo_acha_sem_contato_e_sem_modelo(texto, campo):
    lake = LakeFalso(DA_ANA)
    assert resumo(rodar(lake, texto, (), campo, NAO_CHAMAR)) == [("AAAA1111", "citado", "codigo")]
    assert lake.pedidos[0].codigos == (DO_CAMPO if campo else {"AAAA1111"})


def test_codigo_de_outra_pessoa_entra_marcado_e_sem_cliente_ou_de_duas_pessoas_nao_entra():
    sem_cliente = DA_BIA.model_copy(update={"id_cliente": ""})
    de_bia = DA_BIA.model_copy(update={"codigos": ("BBBB2222", "AAAA1111")})
    resultado = rodar(LakeFalso(DA_ANA, DA_BIA), "my order is BBBB2222")
    perto = ("AAAA1111", "perto_do_citado", "contato")
    assert resumo(resultado) == [perto, ("BBBB2222", "citado", "codigo")]
    resultado = rodar(LakeFalso(DA_ANA, de_bia), "my order is AAAA1111")
    assert resumo(resultado) == [("AAAA1111", "citado", "contato")]
    assert len(rodar(LakeFalso(DA_ANA, sem_cliente), "my order is BBBB2222").pedidos) == 1


@pytest.mark.parametrize(
    ("vinculo", "regra"), [(0.9, "na_janela_confirmado"), (0.1, "na_duvida_todos")]
)
def test_caso_001_pergunta_so_da_compra_na_janela(vinculo, regra):
    antiga = grupo("KF3YMVKE", "ana@aol.com", 176, TELEFONE, 2, ("KF3YMVKE",))
    antiga = antiga.model_copy(update={"gateway": "clickbank"})
    recente = grupo("AIJZA213", "ana@ail.com", 47, TELEFONE, 2)
    lake, perguntar = LakeFalso(antiga, recente), Mock(return_value=Vinculo(vinculo, 0.5))
    texto = "please do not charge the restocking fee"
    conversa = Conversa([Msg("cliente", "t", texto)], T0, (Contato("ana@aol.com"),))

    resultado = identificar(conversa, lake, perguntar, NAO_CHAMAR)

    assert resumo(resultado) == [("AIJZA213", regra, "contato")]
    perguntar.assert_called_once_with(recente)
    assert lake.pedidos[1] == Chaves(telefones={hash_do_telefone(TELEFONE)})
    assert resultado.clientes == (antiga.id_cliente, recente.id_cliente)


def test_codigo_de_outro_cadastro_sem_ligacao_nao_traz_os_outros_pedidos_dele():
    grupos = [grupo("AAAA1111", ANA, 11), grupo("BBBB2222", BIA, 21), grupo("CCCC3333", BIA, 16)]
    lake = Mock(buscar=Mock(return_value=grupos))

    resultado = rodar(lake, "order BBBB2222")

    assert resumo(resultado) == [("BBBB2222", "citado", "codigo")]
    assert resultado.clientes == (DA_ANA.id_cliente,)


def test_telefone_confiavel_do_cadastro_traz_a_outra_conta():
    lake = LakeFalso(*com_telefone(ANA, BIA, quantos=2))
    resultado = rodar(lake, vinculo=0.9)
    contas = [(i, "na_janela_confirmado", "contato") for i in ("ana11111", "bia11111")]
    assert (resumo(resultado), resultado.consultas) == (contas, 2)
    assert [p.prob_vinculo for p in resultado.pedidos] == [0.9, 0.9]
    assert lake.pedidos[1] == Chaves(telefones={hash_do_telefone(TELEFONE)})


@pytest.mark.parametrize(("emails", "quantos", "consultas"), [(2, 9, 1), (4, 1, 2), (2, None, 1)])
def test_telefone_de_muita_gente_nao_junta_contas(emails, quantos, consultas):
    lake = LakeFalso(*com_telefone(*(ANA, BIA, "cau@x.com", "dan@x.com")[:emails], quantos=quantos))
    resultado = rodar(lake)
    assert resumo(resultado) == [("ana11111", "unico_do_cliente", "contato")]
    assert resultado.consultas == consultas


@pytest.mark.parametrize(
    ("da_extracao", "do_vinculo", "total"),
    [
        (0.25, (0.5, 0.125), 0.875),
        (0.25, (0.0, 0.0), 0.25),
        (0.25, (0.5, None), None),
        (0.25, (None, 0.5), None),
        (None, (0.5, 0.5), None),
    ],
)
def test_custo_do_vinculo_soma_no_da_extracao_e_desconhecido_nao_vira_zero(
    da_extracao, do_vinculo, total
):
    uso = Uso("modelo", da_extracao, 10, 5)
    lake = LakeFalso(grupo("ML9", ANA, 30), grupo("ML8", ANA, 40))
    conversa = Conversa([Msg("cliente", "t", "oi")], T0, NINGUEM)
    respostas = [Vinculo(0.9, custo) for custo in do_vinculo]
    perguntar = Mock(side_effect=respostas)
    lidas = Candidatos([], [ANA], [], uso)

    achado = identificar(conversa, lake, perguntar, lambda _: lidas)

    assert achado.uso == Uso("modelo", total, 10, 5)
    perguntar.side_effect = respostas
    sem_extracao = identificar(Conversa([], T0, CONTATO), lake, perguntar).uso
    esperado = None if None in do_vinculo else sum(do_vinculo)
    assert sem_extracao == Uso(None, esperado, None, None)


def test_sem_pergunta_de_vinculo_o_uso_e_so_o_da_extracao():
    lake, extrair = LakeFalso(DA_ANA), lidos(["AAAA1111"])
    assert rodar(lake, contatos=NINGUEM, extrair=extrair).uso is USO
    assert rodar(lake).uso is None


def test_o_modelo_so_le_sem_contato_e_sem_codigo_e_sao_no_maximo_tres_consultas():
    lake = LakeFalso(*com_telefone(ANA, BIA, quantos=2))
    codigos = ["ANA11111", *(f"ZZZZ{n}" for n in NUMEROS)]
    emails, telefones = [f"{n}@x.com" for n in NUMEROS], [f"555123{n}" for n in NUMEROS]
    extrair = lidos(["X@Y.COM", *codigos], emails, telefones)
    resultado = rodar(lake, "order YYYY9999", NINGUEM, extrair=extrair)
    assert ("ana11111", "citado", "ia") in resumo(resultado)
    assert (resultado.consultas, resultado.uso) == (3, USO)
    assert lake.pedidos[1].codigos == set(codigos[:50])
    assert (len(lake.pedidos[1].clientes), len(lake.pedidos[1].telefones)) == (50, 50)


def test_codigo_lido_pelo_modelo_precisa_de_cara_de_codigo():
    lake = LakeFalso(grupo("A1", BIA), grupo("REEMBOLSO", BIA))
    extrair = lidos(["A1", "REEMBOLSO", "ANVZAHAH", "CC-11"])
    assert rodar(lake, "oi", (), extrair=extrair).status == "sem_chave"
    assert [pedido.codigos for pedido in lake.pedidos] == [{"ANVZAHAH", "CC-11"}]


def test_chave_ja_consultada_nao_vai_de_novo_ao_lake():
    resultado = rodar(LakeFalso(), "ZZZZ9999", extrair=lidos(["ZZZZ9999"], [ANA]))
    assert (resultado.status, resultado.consultas, resultado.uso) == ("sem_chave", 1, USO)


def test_contato_ambiguo_para_sem_chamar_o_modelo():
    lake = LakeFalso(*com_telefone(ANA, BIA, quantos=9))
    resultado = rodar(lake, contatos=(Contato(None, TELEFONE),), extrair=NAO_CHAMAR)
    assert (resultado.status, resultado.clientes) == ("ambiguo", ())


@pytest.mark.parametrize(("texto", "emails"), [("#DUPL11", [ANA]), ("#DUPL11 AAAA1111", [])])
def test_codigo_de_duas_pessoas_nao_define_o_dono_nem_bloqueia_a_extracao(texto, emails):
    modelo = Identificadores(order_ids=["DUPL11"], emails=emails, phones=[])
    extrair, lake = partial(candidatos, modelo, uso=USO), LakeFalso(*REPETIDO)
    resultado = rodar(lake, texto, NINGUEM, extrair=extrair)
    assert (resumo(resultado), resultado.uso) == ([("AAAA1111", "citado", "ia")], USO)
    for sem_dono in (None, lidos(["DUPL11"])):
        assert rodar(lake, "oi", NINGUEM, ("DUPL11",), sem_dono).status == "ambiguo"


def test_muitos_codigos_no_texto_nao_tiram_o_do_campo():
    lake = LakeFalso(DA_ANA)
    texto = " ".join(f"ZZZZ{n}" for n in NUMEROS)
    assert rodar(lake, texto, (), ("AAAA1111", texto.replace("Z", "Y"))).status == "encontrado"
    assert len(lake.pedidos[0].codigos) == 100


def test_compra_depois_da_mensagem_fica_fora_da_janela_e_antiga_sai_marcada():
    sem_pedido = rodar(LakeFalso(grupo("A1", ANA, -2)))
    assert (sem_pedido.status, sem_pedido.pedidos) == ("sem_grupo_na_janela", ())
    assert sem_pedido.clientes == (DA_ANA.id_cliente,)
    assert rodar(LakeFalso(grupo("A1", ANA, 90))).pedidos[0].fora_da_garantia is True


@pytest.mark.parametrize("respostas", [[], [[]], [[], com_telefone(ANA, quantos=2)]])
def test_falha_do_lake_em_qualquer_consulta_da_extracao_e_do_vinculo_sobe(respostas):
    lake = Mock(buscar=Mock(side_effect=[*respostas, TimeoutError]))
    with pytest.raises(TimeoutError):
        rodar(lake, contatos=NINGUEM, extrair=lidos(["ANA11111"]))
    with pytest.raises(TimeoutError):
        rodar(LakeFalso(), contatos=NINGUEM, extrair=FALHAR)
    with pytest.raises(TimeoutError):
        identificar(Conversa([], T0, CONTATO), LakeFalso(DA_ANA, grupo("C3", ANA)), FALHAR)


def test_data_sem_fuso_e_recusada_e_repr_nao_mostra_dado():
    with pytest.raises(ValueError, match="fuso"):
        Conversa([], T0.replace(tzinfo=None), CONTATO)
    conversa = Conversa([Msg("cliente", "t", "TEXTO")], T0, (Contato(ANA, TELEFONE),), ("CODIGO",))
    visto = repr([conversa, rodar(LakeFalso(DA_ANA))])
    assert not any(x in visto for x in ("TEXTO", "CODIGO", ANA, TELEFONE, "AAAA1111"))
