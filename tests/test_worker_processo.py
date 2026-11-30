import asyncio
import logging
import signal
import threading

import pytest
from sqlalchemy import create_engine

from athena import worker
from athena.agentes.ligacoes import ligar
from athena.config.settings import Settings
from athena.worker import impedimento, main, servir
from tests.test_worker import oficina
from tests.test_worker_laco import ate

LIGACOES = oficina(None).ligacoes
CHATWOOT = {"chatwoot_api_url": "https://chat.exemplo.com", "chatwoot_conta": 1}
SINAIS = (signal.SIGTERM, signal.SIGINT)


def ignorar(*_):
    pass


def config(**trocas):
    campos = {
        "papel": "worker",
        "database_url": "postgresql://u:s@127.0.0.1:1/nada",
        "chatwoot_api_token": "token-inventado",
        "chatwoot_caixas": "62,63",
        "chatwoot_caixas_atendimento": "62",
    }
    return Settings(_env_file=None, **campos | trocas)


@pytest.fixture
def sinais():
    antigos = {sinal: signal.signal(sinal, ignorar) for sinal in SINAIS}
    yield
    for sinal, antigo in antigos.items():
        signal.signal(sinal, antigo)


@pytest.mark.parametrize(
    ("trocas", "ligacoes", "trecho"),
    [
        ({"chatwoot_caixas_atendimento": ""}, LIGACOES, "CAIXAS_ATENDIMENTO"),
        ({"chatwoot_api_token": None}, LIGACOES, "API_TOKEN"),
        ({"chatwoot_api_token": "  "}, LIGACOES, "API_TOKEN"),
        ({}, None, "portas"),
    ],
)
def test_sem_caixa_sem_token_ou_sem_portas_fica_parado(trocas, ligacoes, trecho):
    assert trecho in impedimento(config(**trocas), ligacoes)
    assert impedimento(config(), LIGACOES) is None


@pytest.mark.parametrize("sinal", SINAIS)
@pytest.mark.parametrize(
    ("trocas", "ligacoes", "parado"),
    [
        ({}, None, True),
        ({"chatwoot_caixas_atendimento": ""}, LIGACOES, True),
        ({"chatwoot_api_token": None}, LIGACOES, True),
        ({}, LIGACOES, False),
    ],
)
def test_sinal_de_parada_encerra_o_worker(
    sinais, monkeypatch, caplog, trocas, ligacoes, parado, sinal
):
    async def trabalhar(_, parar):
        recebidos.append("trabalhar")
        await parar.wait()

    async def rodar():
        tarefa = asyncio.create_task(servir(config(**trocas), None, ligacoes))
        await ate(lambda: "Worker parado" in caplog.text or recebidos, asyncio.Event())
        assert not tarefa.done()
        signal.raise_signal(sinal)
        await asyncio.wait_for(tarefa, 5)

    recebidos = []
    monkeypatch.setattr(worker, "trabalhar", trabalhar)

    asyncio.run(rodar())

    signal.raise_signal(sinal)
    assert recebidos == ([] if parado else ["trabalhar"])
    assert "token-inventado" not in caplog.text


def test_worker_atende_so_as_caixas_de_atendimento_com_o_que_foi_ligado(sinais, monkeypatch):
    async def trabalhar(alvo, _):
        alvos.append(alvo)
        fios.update(await asyncio.gather(*(asyncio.to_thread(ocupar) for _ in range(16))))

    def ocupar():
        juntos.wait(10)
        return threading.get_ident()

    def ligar(*args):
        ligados.append(args)
        return LIGACOES

    alvos, ligados, ajustes = [], [], config(log_level="DEBUG")
    fios, juntos = set(), threading.Barrier(8)
    motor = create_engine(ajustes.database_url)
    monkeypatch.setattr(worker, "trabalhar", trabalhar)
    monkeypatch.setattr(worker, "get_settings", lambda: ajustes)
    monkeypatch.setattr(worker, "get_engine", lambda: motor)
    rede = logging.getLogger("httpx")
    rede.setLevel(logging.DEBUG)

    main(ligar)

    [alvo] = alvos
    assert (alvo.engine, alvo.caixas, alvo.ligacoes) == (motor, frozenset({62}), LIGACOES)
    assert ligados == [(ajustes, motor)]
    assert len(fios) == 8
    assert not rede.isEnabledFor(logging.INFO)
    assert logging.getLogger("athena").level == logging.DEBUG
    motor.dispose()


@pytest.mark.parametrize(
    ("trocas", "aviso"),
    [
        ({"openrouter_api_key": " "}, "ATHENA_OPENROUTER_API_KEY"),
        ({"openrouter_api_key": "chave"}, "sem_configuracao"),
        ({"openrouter_api_key": "chave", **CHATWOOT, "chatwoot_api_token": None}, "sem_conf"),
    ],
)
def test_sem_chave_da_ia_ou_sem_chatwoot_as_portas_nao_ligam(caplog, trocas, aviso):
    assert main.__defaults__ == (ligar,)
    assert ligar(config(**trocas), None) is None
    assert aviso in caplog.text


def test_portas_ligadas_avisam_o_que_esta_desligado_e_o_main_para_limpo(
    sinais, monkeypatch, caplog
):
    async def trabalhar(alvo, parar):
        alvos.append(alvo)
        signal.raise_signal(signal.SIGTERM)
        await asyncio.wait_for(parar.wait(), 5)

    alvos, ajustes = [], config(openrouter_api_key="chave-inventada", **CHATWOOT)
    monkeypatch.setattr(worker, "trabalhar", trabalhar)
    monkeypatch.setattr(worker, "get_settings", lambda: ajustes)
    monkeypatch.setattr(worker, "get_engine", lambda: None)

    main()

    [alvo] = alvos
    assert alvo.ligacoes.versao_catalogo == "v3.4"
    assert "Lake sem ligação" in caplog.text and "Escrita no Chatwoot desligada" in caplog.text
    assert "chave-inventada" not in caplog.text + repr(alvo)
    assert "token-inventado" not in caplog.text + repr(alvo)


def test_worker_nao_sobe_com_papel_de_api(monkeypatch):
    async def subir(*_):
        subiram.append(True)

    subiram = []
    monkeypatch.setattr(worker, "servir", subir)
    monkeypatch.setattr(worker, "get_settings", lambda: config(papel="api"))

    with pytest.raises(RuntimeError, match="ATHENA_PAPEL=worker"):
        main()
    assert subiram == []


@pytest.mark.parametrize("papel", ["api", "worker"])
def test_erro_do_que_falta_em_producao_diz_o_papel(papel):
    with pytest.raises(ValueError, match=f"com ATHENA_PAPEL={papel}: ATHENA_"):
        config(papel=papel, ambiente="producao")
