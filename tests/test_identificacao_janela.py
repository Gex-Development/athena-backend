from datetime import UTC, datetime, timedelta

import pytest

from athena.identificacao.janela import Compra, aplicar_janela, normalizar_codigo

T0 = datetime(2026, 10, 1, 12, tzinfo=UTC)


def compra(id_grupo, dias_antes, codigos=(), produto="memocept"):
    return Compra("buygoods", id_grupo, T0 - timedelta(days=dias_antes), tuple(codigos), produto)


RECENTE = compra("A1", 6, ["A1", "A2", "A3"])
DE_MARCO = compra("ML3", 205, ["ML3"], "memory_lift")
DE_SETEMBRO = compra("ML9", 16, ["ML9"], "memory_lift")


class Jev:
    def __init__(self, **probs):
        self.probs = probs
        self.perguntados = []

    def __call__(self, pedido):
        self.perguntados.append(pedido.id_grupo)
        return self.probs.get(pedido.id_grupo, 0.0)


def resumo(resultado):
    return [(c.compra.id_grupo, c.regra, c.fora_da_garantia) for c in resultado]


@pytest.mark.parametrize(
    ("bruto", "esperado"),
    [
        ("adkz2xxw-b001", "ADKZ2XXW"),
        ("A2KZ8KVJ-L002", "A2KZ8KVJ"),
        ("#123456", "123456"),
        (" # ab12 cd34 .", "AB12CD34"),
        (" ", ""),
    ],
)
def test_normaliza_o_codigo_do_pedido(bruto, esperado):
    assert normalizar_codigo(bruto) == esperado


@pytest.mark.parametrize("codigo", ["a2", " A3-B001 ", "a1-L2"])
def test_codigo_citado_entra_e_a_compra_antiga_fica_fora_sem_perguntar(codigo):
    jev = Jev()

    resultado = aplicar_janela([RECENTE, DE_MARCO], T0, jev, [codigo, "  "])

    assert resumo(resultado) == [("A1", "citado", False)]
    assert jev.perguntados == []


@pytest.mark.parametrize("prob", [0.9, 0.05])
def test_outra_compra_da_janela_depende_do_jev(prob):
    jev = Jev(ML9=prob)

    resultado = aplicar_janela([RECENTE, DE_SETEMBRO], T0, jev, ["A1"])

    assert jev.perguntados == ["ML9"]
    confirmada = [("ML9", "na_janela_confirmado", False)] if prob > 0.5 else []
    assert resumo(resultado) == [("A1", "citado", False), *confirmada]


@pytest.mark.parametrize(("dias", "fora"), [(11, False), (60, False), (61, True), (225, True)])
def test_compra_unica_entra_com_qualquer_idade(dias, fora):
    resultado = aplicar_janela([compra("U1", dias)], T0, Jev())

    assert resumo(resultado) == [("U1", "unico_do_cliente", fora)]


def test_codigo_citado_antigo_entra_fora_da_garantia():
    resultado = aplicar_janela([RECENTE, DE_MARCO], T0, Jev(), ["ML3"])

    assert resumo(resultado) == [("ML3", "citado", True)]


def test_compra_depois_da_primeira_mensagem_nao_conta():
    jev = Jev(D1=1.0)

    resultado = aplicar_janela([RECENTE, compra("D1", -1)], T0, jev)

    assert resumo(resultado) == [("A1", "unico_do_cliente", False)]
    assert jev.perguntados == []


def test_compra_citada_depois_da_primeira_mensagem_entra():
    assert resumo(aplicar_janela([compra("D1", -1)], T0, Jev(), ["D1"])) == [
        ("D1", "citado", False)
    ]


def test_na_duvida_entram_todas_as_da_janela():
    resultado = aplicar_janela([RECENTE, DE_SETEMBRO], T0, Jev(A1=0.3, ML9=0.2))

    assert [c.regra for c in resultado] == ["na_duvida_todos"] * 2
    assert [c.prob_vinculo for c in resultado] == [0.3, 0.2]


def test_mais_de_uma_confirmada_entram_todas():
    resultado = aplicar_janela([RECENTE, DE_SETEMBRO], T0, Jev(A1=0.8, ML9=0.5))

    assert resumo(resultado) == [
        ("A1", "na_janela_confirmado", False),
        ("ML9", "na_janela_confirmado", False),
    ]


def test_so_antigas_sem_confirmacao_entra_a_mais_recente():
    resultado = aplicar_janela([DE_MARCO, compra("X", 273)], T0, Jev())

    assert resumo(resultado) == [("ML3", "mais_recente", True)]


def test_so_antigas_entra_a_que_o_jev_confirma():
    antigas = [compra("MP111", 111), compra("MC69", 69)]

    resultado = aplicar_janela(antigas, T0, Jev(MC69=0.97, MP111=0.05))

    assert resumo(resultado) == [("MC69", "confirmado_antigo", True)]


def test_compra_perto_da_citada_entra_junto_e_a_outra_leva_nao():
    compras = [compra("OUT3", 40), compra("CIT1", 20), compra("DIA2", 19)]

    resultado = aplicar_janela(compras, T0, Jev(OUT3=0.1), ["CIT1"])

    assert resumo(resultado) == [("CIT1", "citado", False), ("DIA2", "perto_do_citado", False)]


def test_codigo_vazio_nao_cita_compra_sem_codigo():
    compras = [compra("A1", 6, [""]), compra("A2", 20)]

    resultado = aplicar_janela(compras, T0, Jev(A2=0.9), ["#", " . "])

    assert resumo(resultado) == [("A2", "na_janela_confirmado", False)]


def test_garantia_conta_o_dia_em_nova_york():
    comprada = datetime(2026, 8, 4, 2, tzinfo=UTC)
    mensagem = datetime(2026, 10, 3, 3, tzinfo=UTC)

    [caso] = aplicar_janela([Compra("buygoods", "A1", comprada)], mensagem, Jev())

    assert caso.fora_da_garantia is False


def test_sem_compra_devolve_vazio():
    assert aplicar_janela([], T0, Jev(), ["X"]) == []
