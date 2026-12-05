import logging
from dataclasses import replace

import httpx
import pytest

from athena.agentes import regras
from athena.agentes.carga import MensagemNaoAchada, carregar_do_chatwoot, falas_de
from athena.agentes.modelos import EntradaRecusada
from athena.config.settings import Settings
from athena.ferramentas.chatwoot.leitura import ClienteLeitura
from athena.ferramentas.chatwoot.modelos import Mensagem, ler
from athena.ferramentas.contratos import Canal
from athena.ferramentas.regras import guarda_flood
from athena.fila import Item
from tests.chatwoot_falso import CLIENTE, Chatwoot, conversa, mensagem
from tests.test_chatwoot_escrita import BASE
from tests.test_modelos_fluxo import FICHA
from tests.test_regras_fluxo import DIA, classe, irritacao

ITEM = Item(id=5, mensagem_id=900, conversa_id=702, caixa_id=62, tentativas=2, posse=None)
CARTAO = "4111 1111 1111 1111"


def chatwoot(*mensagens, **campos):
    falso = Chatwoot([conversa(702, **campos)])
    falso.mensagens[702] = list(mensagens)
    return falso


def carregar(*mensagens, item=ITEM, caixas="62", sms=frozenset(), **campos):
    ajustes = BASE | {"chatwoot_caixas": caixas, "chatwoot_caixas_atendimento": ""}
    leitor = ClienteLeitura(Settings(**ajustes), chatwoot(*mensagens, **campos).http)
    return carregar_do_chatwoot(leitor, item, caixas_sms=sms)


def do_agente(numero, **campos):
    return mensagem(numero, message_type=1, sender={"id": 9, "type": "user"}, **campos)


def test_monta_a_entrada_congelada_na_mensagem_atendida():
    lida = carregar(
        mensagem(898, content="primeira"),
        do_agente(899, content="resposta"),
        mensagem(900, content=f"meu cartão é {CARTAO}"),
        mensagem(901, content="depois"),
    )

    assert (lida.fila_id, lida.tentativa, lida.caixa_id, lida.mensagem_id) == (5, 2, 62, 900)
    assert [f.autor for f in lida.falas] == ["cliente", "agente", "cliente"]
    assert lida.mensagem.texto == lida.falas[-1].texto == "meu cartão é [cartão final 1111]"
    assert (lida.mensagem.conversa_id, lida.mensagem.contato_id) == (702, 5)
    assert [m.texto for m in lida.recentes] == ["primeira"]
    assert lida.original is None
    assert (lida.nome, lida.email, lida.telefone) == ("Ana Inventada", CLIENTE, "+5511999998888")
    for segredo in ("Ana Inventada", CLIENTE, "primeira", "cartão"):
        assert segredo not in repr(lida)


def test_nota_privada_atividade_e_modelo_nao_entram_na_conversa():
    lida = carregar(
        do_agente(890, private=True),
        mensagem(891, message_type=2),
        mensagem(892, message_type=3),
        mensagem(900),
    )

    assert [f.texto for f in lida.falas] == ["texto 900"]
    assert lida.recusas_anteriores == 0


def test_codigo_da_48h_em_nota_privada_ou_depois_da_atendida_nao_marca_a_celula():
    lida = carregar(
        do_agente(899, content="Ref RCV48H", private=True),
        mensagem(900),
        mensagem(901, content="Ref RCV48H"),
    )
    marcada = carregar(mensagem(899, content="Ref RCV48H"), mensagem(900))

    assert (lida.celula_48h, marcada.celula_48h) == (False, True)


@pytest.mark.parametrize(
    ("contato", "esperado"),
    [
        ({"phone_number": "+15593636464"}, Canal.SMS),
        ({"phone_number": "+15593636464", "email": "ana@exemplo.com"}, Canal.EMAIL),
        ({}, Canal.EMAIL),
    ],
)
def test_caixa_de_api_com_contato_so_de_telefone_e_sms(contato, esperado):
    sender = {"id": 5, "name": "Ana Inventada"} | contato

    assert (
        carregar(mensagem(900), meta={"channel": "Channel::Api", "sender": sender}).canal
        == esperado
    )


def test_caixa_da_lista_de_sms_e_sms_mesmo_com_e_mail_no_contato():
    assert carregar(mensagem(900)).canal == Canal.EMAIL
    assert carregar(mensagem(900), sms={62}).canal == Canal.SMS


@pytest.mark.parametrize(
    ("canal", "esperado"),
    [
        ("Channel::Email", Canal.EMAIL),
        ("Channel::Sms", Canal.SMS),
        ("Channel::TwilioSms", Canal.SMS),
        ("Channel::Whatsapp", Canal.WHATSAPP),
        ("Channel::Api", Canal.EMAIL),
        (None, Canal.EMAIL),
    ],
)
def test_canal_vem_da_caixa_e_o_desconhecido_segue_o_formato_de_email(canal, esperado):
    contato = {"id": 5, "name": "Ana Inventada"}

    assert carregar(mensagem(900), meta={"channel": canal, "sender": contato}).canal == esperado


def test_mensagem_so_com_anexo_entra_sem_texto_e_nao_conta_como_repetida():
    anexo = {"attachments": [{"file_type": "image", "data_url": "https://x/a.png"}]}
    lida = carregar(
        mensagem(899, content=None, **anexo),
        mensagem(900, content=None, **anexo),
    )

    assert ([f.texto for f in lida.falas], lida.mensagem.texto, lida.recentes) == ([""], "", [])
    assert not guarda_flood(lida, lida.recentes).barrada


def test_mensagens_agrupadas_pelo_item_nao_contam_na_guarda_de_flood():
    repetidas = [mensagem(numero, content="mesmo texto") for numero in (898, 899, 900)]
    sozinha = carregar(*repetidas)
    em_grupo = carregar(*repetidas, item=replace(ITEM, mensagens_agrupadas=(899,)))

    assert [len(lida.recentes) for lida in (sozinha, em_grupo)] == [2, 1]
    assert guarda_flood(sozinha, sozinha.recentes).motivo == "duplicada"
    grupo_todo = carregar(*repetidas, item=replace(ITEM, mensagens_agrupadas=(898, 899)))
    assert grupo_todo.recentes == []
    assert not guarda_flood(grupo_todo, grupo_todo.recentes).barrada
    assert len(grupo_todo.falas) == 3


@pytest.mark.parametrize(
    ("mensagens", "campos", "erro"),
    [
        ([mensagem(899)], {}, MensagemNaoAchada),
        ([mensagem(900, message_type=1)], {}, EntradaRecusada),
        ([mensagem(900, private=True)], {}, EntradaRecusada),
        ([mensagem(900)], {"inbox_id": 70}, EntradaRecusada),
        ([mensagem(900)], {"account_id": 3}, EntradaRecusada),
        ([mensagem(900)], {"meta": {"channel": "Channel::Api"}}, EntradaRecusada),
        ([mensagem(900)], {"caixas": ""}, EntradaRecusada),
    ],
)
def test_o_que_nao_e_mensagem_de_cliente_da_caixa_nao_vira_entrada(mensagens, campos, erro, caplog):
    with caplog.at_level(logging.DEBUG), pytest.raises(erro) as falha:
        carregar(*mensagens, **campos)

    assert "texto 900" not in str(falha.value) + caplog.text


def test_conversa_ja_respondida_nao_sabe_quantas_recusas_houve_e_a_oferta_e_de_uma_pessoa():
    lida = carregar(do_agente(899), mensagem(900))
    avaliacao = regras.avaliar(classe(), FICHA, irritacao(2), 1)

    sem_saber = regras.escolher_oferta(classe(), avaliacao, FICHA, lida.recusas_anteriores, DIA)
    primeira = regras.escolher_oferta(classe(), avaliacao, FICHA, 0, DIA)

    assert lida.recusas_anteriores is None
    assert (sem_saber.oferta.precisa_humano, primeira.oferta.precisa_humano) == (True, False)
    assert sem_saber.oferta.percentual == primeira.oferta.percentual


@pytest.mark.parametrize("notas", [98, 99, 100, 150])
@pytest.mark.parametrize("campos", [{"private": True}, {"message_type": 2}])
def test_leitura_que_nao_chega_ao_comeco_nao_prova_que_ninguem_respondeu(notas, campos):
    antigas = [do_agente(800, content="oferecemos 5%")]
    antigas += [mensagem(801 + i, **campos) for i in range(notas)]

    lida = carregar(*antigas, mensagem(960), item=replace(ITEM, mensagem_id=960))

    assert lida.recusas_anteriores is None


def test_resposta_da_equipe_so_com_anexo_conta_como_resposta_sem_virar_fala():
    lida = carregar(do_agente(899, content=None), mensagem(900))

    assert ([f.autor for f in lida.falas], lida.recusas_anteriores) == (["cliente"], None)


def test_falas_de_uma_conversa_servem_ao_chat():
    lidas = [ler(Mensagem, m) for m in (mensagem(1), do_agente(2), do_agente(3, private=True))]

    assert [f.autor for f in falas_de(lidas)] == ["cliente", "agente"]


@pytest.mark.parametrize(
    ("outras", "falta"), [(httpx.Response(500), "leitura_falhou"), (None, None)]
)
def test_checagem_do_duplicado_pulada_fica_na_entrada(outras, falta):
    falso = chatwoot(mensagem(900))
    if outras is not None:
        falso.fixas["/contacts/5/conversations"] = outras
    ajustes = BASE | {"chatwoot_caixas": "62", "chatwoot_caixas_atendimento": ""}
    lida = carregar_do_chatwoot(ClienteLeitura(Settings(**ajustes), falso.http), ITEM)

    assert (lida.original, lida.duplicado_sem_checagem) == (None, falta)
