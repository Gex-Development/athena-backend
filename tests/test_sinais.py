import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import Mock

import httpx
import pytest

from athena.ferramentas.contratos import EntradaClassificacao, Fala
from athena.ferramentas.sinais import medir_irritacao, medir_sinais, mensagens_na_ultima_hora
from athena.ia.openrouter import ErroFormato, ErroSemSaldo
from athena.sensor.celula import pergunta_da_celula
from athena.sensor.consulta import Sensor
from athena.sensor.faixas import Cortes
from tests.jev_falso import CATALOGO, JevFalso, escolha

AGORA = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
NIVEIS = ["calm", "slightly annoyed", "annoyed", "angry", "furious (threats, insults, caps)"]
SHA_DA_CELULA = "466cf30781e6f9ac370e18399c9490beb478438c010a2cd66467d66d282cae8c"
ENCAMINHADA = (
    "---------- Forwarded message ---------\nFrom: Ana <ana@exemplo.com>\n"
    "> I already mailed the bottles back"
)


def fala(minutos_atras, autor="cliente", texto="oi"):
    return Fala(autor=autor, em_utc=AGORA - timedelta(minutes=minutos_atras), texto=texto)


def nivel(valor, confianca=0.95):
    return {"type": "score", "probabilities": {str(valor): 1.0}, "confidence": confianca}


def medir(jev, *falas, ler=dict):
    entrada = EntradaClassificacao(
        conversa_id=7,
        canal="email",
        falas=falas or [fala(0)],
        produto="Alpha",
        resumo_pedido={"identified": True},
    )
    return medir_irritacao(entrada, Sensor(CATALOGO, ler, "chave", jev.sensor().cliente))


@pytest.mark.parametrize(
    ("resposta", "lida"),
    [
        ({"type": "noul", "noul": 0.95}, True),
        ({"type": "noul", "noul": 0.66}, True),
        ({"type": "noul", "noul": 0.03}, False),
        ({"type": "noul", "noul": 0.64}, None),
        ({"type": "noul", "noul": 0.36}, None),
        (None, None),
        (escolha("true"), None),
        (httpx.Response(402), None),
    ],
)
def test_ameaca_de_disputa_vem_da_a5_e_falha_ou_incerteza_fica_sem_leitura(resposta, lida):
    jev = JevFalso(nivel(2), resposta, escolha("sac"))
    entrada = EntradaClassificacao(conversa_id=7, canal="email", falas=[fala(0)])
    sensor = Sensor(CATALOGO, dict, "chave", jev.sensor().cliente)

    saida = medir_sinais(entrada, sensor, True)

    assert (saida.irritacao.irritacao, saida.ameaca_disputa) == (3, lida)
    assert jev.perguntas == ["A4", "A5", "CEL"]
    assert jev.pedidos[0]["state"] == jev.pedidos[1]["state"]


def test_leitura_da_ameaca_desligada_nao_pergunta_a_a5_e_fica_sem_leitura():
    jev = JevFalso(nivel(2), escolha("sac"))
    entrada = EntradaClassificacao(conversa_id=7, canal="email", falas=[fala(0)])

    saida = medir_sinais(entrada, Sensor(CATALOGO, dict, "chave", jev.sensor().cliente), False)

    assert (saida.irritacao.irritacao, saida.ameaca_disputa) == (3, None)
    assert jev.perguntas == ["A4", "CEL"]


@pytest.mark.parametrize(
    ("resposta", "lida"),
    [
        (escolha("backoffice", 0.85), ("bko", "alta")),
        (escolha("retencao", 0.84), ("retencao", "a_confirmar")),
        (escolha("sac", 0.64), ("sac", "indefinido")),
        (httpx.Response(402), (None, "indefinido")),
    ],
)
def test_celula_vem_de_uma_pergunta_so_com_a_ultima_fala_e_le_email_encaminhado(resposta, lida):
    jev = JevFalso(nivel(2), resposta)
    falas = [fala(9, texto="antiga"), fala(5, "agente", "meio"), fala(0, texto=ENCAMINHADA)]
    entrada = EntradaClassificacao(conversa_id=7, canal="email", falas=falas, produto="Alpha")

    saida = medir_sinais(entrada, Sensor(CATALOGO, dict, "chave", jev.sensor().cliente), False)

    assert (saida.celula.celula, saida.celula.confianca) == lida
    estado = jev.pedidos[1]["state"]
    assert [(m["from"], m["text"]) for m in estado["conversation"]] == [
        ("customer", "I already mailed the bottles back")
    ]
    assert (estado["channel"], estado["order_summary"]) == ("email", {"identified": False})
    assert (jev.perguntas, "inbox_product" in estado) == (["A4", "CEL"], False)


def test_pergunta_da_celula_e_a_que_foi_testada():
    pergunta = pergunta_da_celula()
    partes = [pergunta.tipo, pergunta.instrucao, pergunta.criterios]
    texto = json.dumps(partes, ensure_ascii=False, sort_keys=True)

    assert hashlib.sha256(texto.encode()).hexdigest() == SHA_DA_CELULA
    assert (pergunta.cortes.alto, pergunta.cortes.baixo) == (0.85, 0.65)


def test_os_cinco_niveis_do_catalogo_viram_irritacao_de_um_a_cinco():
    assert CATALOGO.perguntas["A4"].criterios == NIVEIS
    for no_jev in range(len(NIVEIS)):
        saida = medir(JevFalso(nivel(no_jev)))
        assert (saida.irritacao, saida.confianca, saida.custo_usd) == (no_jev + 1, "alta", 0.01)


@pytest.mark.parametrize(
    ("confianca", "faixa", "irritacao"),
    [
        (0.85, "alta", 5),
        (0.84, "a_confirmar", 5),
        (0.65, "a_confirmar", 5),
        (0.64, "indefinido", None),
    ],
)
def test_nivel_sai_com_a_faixa_e_fica_vazio_quando_indefinido(confianca, faixa, irritacao):
    saida = medir(JevFalso(nivel(4, confianca)))

    assert saida.model_dump() == {"irritacao": irritacao, "confianca": faixa, "custo_usd": 0.01}


def test_corte_certificado_vale_para_a_irritacao():
    ler = Mock(return_value={"A4": Cortes(alto=0.99, baixo=0.97)})

    saida = medir(JevFalso(nivel(4, 0.96)), ler=ler)

    assert (saida.irritacao, saida.confianca) == (None, "indefinido")
    ler.assert_called_once_with()


def test_sem_resposta_do_jev_a_irritacao_fica_vazia_e_o_custo_sai():
    saida = medir(JevFalso(None))

    assert (saida.irritacao, saida.confianca, saida.custo_usd) == (None, "indefinido", 0.01)


@pytest.mark.parametrize("custo", [None, "NaN", "Infinity", -0.01])
def test_custo_desconhecido_nao_vira_zero_nem_perde_o_nivel(custo):
    saida = medir(JevFalso(nivel(2), custo=custo))

    assert (saida.irritacao, saida.custo_usd) == (3, None)


@pytest.mark.parametrize("custo", ["abc", "", "0,01", True, [1], {}])
def test_custo_que_nao_e_numero_fica_desconhecido_e_nao_perde_o_nivel(custo):
    jev = JevFalso(nivel(2))
    jev.uso = {"cost": custo}

    saida = medir(jev)

    assert (saida.irritacao, saida.custo_usd) == (3, None)


@pytest.mark.parametrize("resposta", [nivel(2), None])
@pytest.mark.parametrize("uso", [{"cost": 0.01, "input_tokens": "abc"}, "x", [1]])
def test_uso_ilegivel_e_erro_de_formato(uso, resposta):
    jev = JevFalso(resposta)
    jev.uso = uso

    with pytest.raises(ErroFormato):
        medir(jev)


@pytest.mark.parametrize(
    ("resposta", "erro"),
    [
        (httpx.Response(402), ErroSemSaldo),
        (nivel(5), ErroFormato),
        (nivel(0, 1.01), ErroFormato),
        ({"type": "score", "confidence": 0.9}, ErroFormato),
    ],
)
def test_falha_do_jev_sobe(resposta, erro):
    with pytest.raises(erro):
        medir(JevFalso(resposta))


def test_alvo_e_a_ultima_fala_do_cliente_com_texto_e_o_que_vem_depois_nao_entra():
    jev = JevFalso(nivel(1))
    antes = [fala(9, texto="antes ana@exemplo.com"), fala(7, "agente", "meio")]

    medir(jev, fala(1, "agente"), fala(2, texto=" \n> citado"), *antes, fala(5, texto="alvo"))

    [pedido] = jev.pedidos
    estado = pedido["state"]
    assert [(m["from"], m["text"], m.get("target")) for m in estado["conversation"]] == [
        ("customer", "antes [EMAIL]", None),
        ("agent", "meio", None),
        ("customer", "alvo", True),
    ]
    assert (estado["channel"], estado["inbox_product"]) == ("email", "Alpha")
    assert estado["order_summary"] == {"identified": True}
    assert (pedido["session_id"], jev.perguntas) == ("conv-7", ["A4"])


@pytest.mark.parametrize(
    ("texto", "medido"),
    [
        ("On my last order your agent wrote: lies", "On my last order your agent wrote: lies"),
        (
            "Em 3 dias ninguém escreveu: quero meu dinheiro",
            "Em 3 dias ninguém escreveu: quero meu dinheiro",
        ),
        ("nova\nOn Monday Ana wrote: oi", "nova"),
        ("On Monday Ana wrote:\n> oi\nnova", "nova"),
    ],
)
def test_texto_apos_cabecalho_de_resposta_so_conta_se_houver_citacao(texto, medido):
    jev = JevFalso(nivel(1))

    medir(jev, fala(5, texto="antiga"), fala(0, texto=texto))

    alvo = jev.pedidos[0]["state"]["conversation"][-1]
    assert (alvo["text"], alvo["target"]) == (medido, True)


def test_empate_de_horario_mantem_a_ordem_recebida():
    jev = JevFalso(nivel(1))

    medir(jev, fala(0, texto="primeira"), fala(0, texto="segunda"))

    conversa = jev.pedidos[0]["state"]["conversation"]
    lidas = [(m["text"], m.get("target")) for m in conversa]
    assert lidas == [("primeira", None), ("segunda", True)]


def test_conversa_grande_demais_encolhe_sem_perder_o_alvo():
    jev = JevFalso(httpx.Response(400, text="max_tokens_exceeded"), nivel(3))

    saida = medir(jev, *[fala(minuto, texto=f"fala {minuto}") for minuto in range(45)])

    maior, menor = [pedido["state"]["conversation"] for pedido in jev.pedidos]
    assert len(menor) < len(maior) == 45
    assert (menor[-1]["text"], menor[-1]["target"], saida.irritacao) == ("fala 0", True, 4)


@pytest.mark.parametrize(
    "falas",
    [
        [fala(1, "agente")],
        [fala(1, texto=""), fala(2, texto="> a")],
        [fala(1, texto="On Monday Ana wrote:\noi")],
    ],
)
def test_sem_fala_do_cliente_com_texto_nao_le_os_cortes_nem_chama_o_jev(falas):
    jev, ler = JevFalso(), Mock()

    saida = medir(jev, *falas, ler=ler)

    assert (saida.irritacao, saida.confianca, saida.custo_usd) == (None, "indefinido", 0.0)
    assert (jev.pedidos, ler.called) == ([], False)


def test_ultima_hora_conta_so_o_cliente_e_respeita_as_bordas():
    falas = [fala(60), fala(0), fala(61), fala(59, texto=""), fala(-1), fala(5, "agente")]
    brasilia = AGORA.astimezone(timezone(timedelta(hours=-3)))

    assert mensagens_na_ultima_hora(falas, AGORA) == 2
    assert mensagens_na_ultima_hora(falas, brasilia) == 2
    assert mensagens_na_ultima_hora([fala(5), fala(5)], AGORA) == 2
    assert mensagens_na_ultima_hora([], AGORA) == 0
    assert mensagens_na_ultima_hora(falas, datetime.min.replace(tzinfo=UTC)) == 0


@pytest.mark.parametrize("falas", [[], [fala(0)]])
def test_ultima_hora_recusa_horario_sem_fuso(falas):
    with pytest.raises(ValueError, match="com fuso"):
        mensagens_na_ultima_hora(falas, AGORA.replace(tzinfo=None))
