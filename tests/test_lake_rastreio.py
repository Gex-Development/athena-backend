from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from athena.ferramentas.contratos import EntradaRastreio, Rastreio, SaidaRastreio
from athena.ferramentas.rastreio import lake_rastreio


class FonteFalsa:
    def __init__(self, *achados):
        self.achados, self.situacao = achados, "pedido_achado"
        self.pedidos = []

    def rastreios(self, codigo, plataforma):
        self.pedidos.append((codigo, plataforma))
        return SaidaRastreio(situacao=self.situacao, rastreios=list(self.achados))


def entrada(codigo="AAAA1111", plataforma="buygoods"):
    return EntradaRastreio(codigo=codigo, plataforma=plataforma)


def envio(codigo, dia=None):
    enviado = datetime(2026, 11, dia, tzinfo=UTC) if dia else None
    return Rastreio(codigo_rastreio=codigo, transportadora="USPS", enviado_em=enviado)


def test_devolve_todos_os_envios_do_mais_novo_para_o_mais_antigo():
    fonte = FonteFalsa(envio("SEM-DATA"), envio("ANTIGO", 1), envio("NOVO", 9), envio("ANTIGO", 1))

    saida = lake_rastreio(entrada(" #aaaa1111-B01"), fonte)

    assert [r.codigo_rastreio for r in saida.rastreios] == ["NOVO", "ANTIGO", "SEM-DATA"]
    assert fonte.pedidos == [("AAAA1111", "buygoods")]


def test_pedido_sem_envio_devolve_lista_vazia():
    assert lake_rastreio(entrada(), FonteFalsa()).rastreios == []


@pytest.mark.parametrize("plataforma", [{}, {"plataforma": None}, {"plataforma": " "}])
def test_sem_plataforma_e_recusado_para_nao_misturar_envios_de_dois_clientes(plataforma):
    with pytest.raises(ValidationError):
        EntradaRastreio(codigo="12345", **plataforma)


def test_codigo_vazio_nao_consulta():
    fonte = FonteFalsa(envio("X", 1))

    assert lake_rastreio(entrada(" # "), fonte) == SaidaRastreio(situacao="pedido_nao_achado")
    assert fonte.pedidos == []


def test_situacao_da_fonte_chega_na_saida():
    fonte = FonteFalsa()
    fonte.situacao = "dois_clientes"

    assert lake_rastreio(entrada(), fonte) == SaidaRastreio(situacao="dois_clientes")


def test_falha_do_lake_sobe_e_nao_vira_sem_envio():
    class FonteQuebrada:
        def rastreios(self, codigo, plataforma):
            raise TimeoutError

    with pytest.raises(TimeoutError):
        lake_rastreio(entrada(), FonteQuebrada())


@pytest.mark.parametrize("campo", ["enviado_em", "entregue_em"])
def test_data_sem_fuso_e_recusada(campo):
    with pytest.raises(ValidationError):
        Rastreio(**{campo: "2026-11-27T12:00:00"})


def test_o_codigo_nao_aparece_no_repr():
    assert "SEGREDO" not in repr(envio("SEGREDO", 1)) + repr(entrada("SEGREDO"))
