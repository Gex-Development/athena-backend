from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from athena.agentes.modelos import Rascunho, SaidaOferta, SaidaPedido
from athena.ferramentas.contratos import FichaPedido, Oferta, PedidoEncontrado
from tests.fluxo_falso import AGORA, TEXTO, entrada, fala, mensagem

PEDIDO = PedidoEncontrado(
    codigo="AB12CD34", grupo="g1", plataforma="buygoods", como_achou="contato"
)
FICHA = FichaPedido(
    codigo="AB12CD34",
    plataforma="buygoods",
    valor_sem_taxas_usd="90",
    valor_cobrado_usd="100",
    desfecho="sem_estorno",
    garantia_ate=AGORA.date(),
)


def test_entrada_nao_mostra_texto_nem_contato():
    visivel = repr(entrada(recentes=[mensagem("outra-frase", 3)], codigo="AB12CD34"))

    for segredo in (TEXTO, "outra-frase", "ana@exemplo.com", "305 555", "AB12CD34"):
        assert segredo not in visivel


def recebida(quando):
    return {"mensagem": mensagem().model_copy(update={"recebida_em": quando})}


@pytest.mark.parametrize(
    ("campos", "aviso"),
    [
        ({"falas": []}, "at least 1 item"),
        (recebida(AGORA.replace(tzinfo=None)), "precisa de fuso"),
        (recebida(datetime.min.replace(tzinfo=timezone(timedelta(hours=1)))), "fora do intervalo"),
        ({"falas": [fala(), fala(minutos=-1, autor="agente")]}, "só pode ir até a mensagem"),
        ({"recentes": [mensagem(minutos=-1)]}, "só pode ir até a mensagem"),
    ],
)
def test_conversa_invalida_e_recusada_sem_mostrar_o_texto(campos, aviso):
    with pytest.raises(ValidationError, match=aviso) as falha:
        entrada(**campos)

    assert TEXTO not in str(falha.value)


def test_fala_no_mesmo_instante_da_mensagem_entra():
    iguais = entrada(falas=[fala(minutos=1), fala()], recentes=[mensagem("antes", 0)])

    assert [f.em_utc for f in iguais.falas] == [AGORA - timedelta(minutes=1), AGORA]


@pytest.mark.parametrize(
    "campos",
    [
        {"situacao": "encontrado"},
        {"situacao": "ambiguo", "pedidos": [PEDIDO]},
        {"situacao": "indisponivel", "ficha": FICHA},
        {"situacao": "sem_chave", "rastreios": [{}]},
    ],
)
def test_pedido_so_aparece_quando_foi_encontrado(campos):
    with pytest.raises(ValidationError):
        SaidaPedido(**campos)


def test_pedido_encontrado_traz_ficha_e_rastreio():
    saida = SaidaPedido(situacao="encontrado", pedidos=[PEDIDO], ficha=FICHA, rastreios=[{}])

    assert (saida.pedidos, saida.ficha, len(saida.rastreios)) == ([PEDIDO], FICHA, 1)
    assert "AB12CD34" not in repr(saida)


def test_oferta_e_rascunho_trazem_o_conteudo_ou_a_razao():
    oferta = Oferta(percentual="0.05", valor_usd="4.50", base_usd="90")

    assert SaidaOferta(oferta=oferta).sem_oferta is None
    assert "Dear" not in repr(Rascunho(texto="Dear customer"))
    for modelo, campos in (
        (SaidaOferta, {}),
        (SaidaOferta, {"oferta": oferta, "sem_oferta": "motivo"}),
        (Rascunho, {}),
        (Rascunho, {"texto": "Dear customer", "sem_texto": "reprovado"}),
        *((Rascunho, {"texto": vazio}) for vazio in ("", " \n\u00a0")),
    ):
        with pytest.raises(ValidationError):
            modelo(**campos)
