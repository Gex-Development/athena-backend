import base64
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from athena.config import settings as modulo_settings
from athena.config.settings import OBRIGATORIAS_PRODUCAO, Settings
from athena.main import criar_agent_os

RAIZ = Path(__file__).resolve().parent.parent
COMPLETO = {
    "ambiente": "producao",
    "database_url": "postgresql://u:s@h/db",
    "chatwoot_conta": 1,
    "integrations_key": base64.b64encode(b"k" * 32).decode(),
}


def completo(papel: str) -> dict:
    valores = {campo: "valor-de-teste" for campo in OBRIGATORIAS_PRODUCAO[papel]}
    return valores | COMPLETO | {"papel": papel}


@pytest.fixture(autouse=True)
def sem_ambiente(monkeypatch):
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for campo in Settings.model_fields:
        monkeypatch.delenv(Settings.nome_da_variavel(campo), raising=False)
    yield


@pytest.mark.parametrize("papel", ["api", "worker"])
def test_cada_papel_exige_so_as_proprias_variaveis(papel):
    assert Settings(**completo(papel)).papel == papel
    for campo in OBRIGATORIAS_PRODUCAO[papel]:
        valores = completo(papel)
        del valores[campo]
        with pytest.raises(ValidationError, match=Settings.nome_da_variavel(campo)):
            Settings(**valores)


def test_origens_vazias_nao_caem_no_endereco_local():
    for vazio in ("", " , "):
        with pytest.raises(ValidationError, match="ATHENA_ORIGENS_PERMITIDAS"):
            Settings(**completo("api") | {"origens_permitidas": vazio})


def test_chave_de_integracoes_aceita_base64_url_safe():
    chave = bytes(range(224, 256))
    padrao = base64.b64encode(chave).decode()

    for valor in (padrao, base64.urlsafe_b64encode(chave).decode().rstrip("=")):
        settings = Settings(database_url="postgresql://u:s@h/db", integrations_key=valor)
        assert settings.integrations_key == padrao


def test_ids_das_planilhas_aceitam_link_ou_id_sem_repetir(monkeypatch):
    um, dois, tres = "1" + "a" * 30, "1" + "b-_" * 10, "1" + "A" * 30
    links = "https://docs.google.com/spreadsheets"
    detalhe = f"edit?usp=sharing&ouid={'1' * 21}&resourcekey=0-{'k' * 22}#gid=0&range=A1:B2"
    valor = f" {links}/d/{um}/{detalhe} , {dois},,{um},{links}/u/1/d/{tres},{links}/d/{um}/"
    monkeypatch.setenv("ATHENA_PLANILHAS_IDS", valor)
    settings = Settings(database_url="postgresql://u:s@h/db")

    assert settings.ids_das_planilhas == [um, dois, tres]
    assert um not in repr(settings)
    for vazio in ("", " , "):
        monkeypatch.setenv("ATHENA_PLANILHAS_IDS", vazio)
        assert Settings(database_url="postgresql://u:s@h/db").ids_das_planilhas == []


@pytest.mark.parametrize(
    "valor",
    [
        "curto",
        f"https://exemplo.com/d/{'a' * 30}",
        f"https://docs.google.com/document/d/{'a' * 30}/edit",
        f"https://docs.google.com/spreadsheets/d/e/2PACX-{'a' * 30}/pubhtml",
        *(
            f"https://docs.google.com/spreadsheets/d/{'a' * 30}/edit{resto}"
            for resto in (
                *(" c", " c", " c", "，c", "|c", ";c", "://c"),
                *(f"{sinal}{'c' * 25}" for sinal in ("", "/", "&", "#gid=0")),
                *(
                    f"{sinal}https://docs.google.com/spreadsheets/d/{'c' * 30}/edit"
                    for sinal in ("", "#gid=0", " ", "|", "，")
                ),
            )
        ),
        f"{'a' * 30}/edit",
        f"{'a' * 30};{'c' * 30}",
        "a" * 24,
        "a" * 129,
        "ç" * 30,
    ],
)
def test_id_de_planilha_invalido_e_recusado_sem_mostrar_o_valor(valor):
    with pytest.raises(ValidationError, match="ATHENA_PLANILHAS_IDS") as falha:
        Settings(database_url="postgresql://u:s@h/db", planilhas_ids=f"{'b' * 30},{valor}")

    assert valor not in str(falha.value)
    assert "b" * 30 not in str(falha.value)


def test_worker_nao_recebe_chaves_de_login():
    assert not {"jwt_chave_privada", "google_client_secret", "smtp_senha"} & set(
        OBRIGATORIAS_PRODUCAO["worker"]
    )


def test_aws_profile_so_no_ambiente_local(monkeypatch):
    monkeypatch.setenv("AWS_PROFILE", "default")

    with pytest.raises(ValidationError, match="AWS_PROFILE"):
        Settings(**completo("worker"))
    assert Settings(database_url="postgresql://u:s@h/db").aws_profile == "default"


def test_chave_de_integracoes_invalida_nao_aparece_no_erro():
    with pytest.raises(ValidationError) as falha:
        Settings(database_url="postgresql://u:senha-do-banco@h/db", integrations_key="chave-curta")

    assert "32 bytes" in str(falha.value)
    assert "chave-curta" not in str(falha.value)
    assert "senha-do-banco" not in str(falha.value)


def test_teto_de_bytes_do_lake_tem_padrao_e_o_minimo_da_aws(monkeypatch):
    base = {"database_url": "postgresql://u:s@h/db"}

    assert Settings(**base).lake_teto_bytes == 5 * 1024**3
    assert int(exemplo()["ATHENA_LAKE_TETO_BYTES"]) == 5 * 1024**3
    monkeypatch.setenv("ATHENA_LAKE_TETO_BYTES", "10000000")
    assert Settings(**base).lake_teto_bytes == 10_000_000
    monkeypatch.setenv("ATHENA_LAKE_TETO_BYTES", "9999999")
    with pytest.raises(ValidationError, match="greater than or equal"):
        Settings(**base)


def test_segredos_fora_do_repr():
    texto = repr(Settings(**completo("api") | {"openrouter_api_key": "chave-secreta"}))

    assert "chave-secreta" not in texto
    assert "u:s@h" not in texto


def test_cors_aceita_so_as_origens_permitidas(monkeypatch):
    monkeypatch.setenv("ATHENA_DATABASE_URL", "postgresql://u:s@h/db")
    monkeypatch.setenv("ATHENA_ORIGENS_PERMITIDAS", "https://athena.exemplo.com/")
    modulo_settings.get_settings.cache_clear()
    cliente = TestClient(criar_agent_os().get_app())

    def origem_aceita(origem: str) -> bool:
        pedido = {"Origin": origem, "Access-Control-Request-Method": "GET"}
        resposta = cliente.options("/health", headers=pedido)
        return resposta.headers.get("access-control-allow-origin") == origem

    aceitas = [origem_aceita("https://athena.exemplo.com"), origem_aceita("https://os.agno.com")]
    modulo_settings.get_settings.cache_clear()

    assert aceitas == [True, False]


def test_api_nao_sobe_com_papel_de_worker(monkeypatch):
    monkeypatch.setenv("ATHENA_DATABASE_URL", "postgresql://u:s@h/db")
    monkeypatch.setenv("ATHENA_PAPEL", "worker")
    modulo_settings.get_settings.cache_clear()

    with pytest.raises(RuntimeError, match="ATHENA_PAPEL=api"):
        criar_agent_os()
    modulo_settings.get_settings.cache_clear()


def com_caixas(leitura: str = "", atendimento: str = "") -> Settings:
    listas = {"chatwoot_caixas": leitura, "chatwoot_caixas_atendimento": atendimento}
    return Settings(database_url="postgresql://u:s@h/db", **listas)


def test_caixas_vazias_nao_liberam_nenhuma():
    for settings in (com_caixas(), com_caixas(" , ", " ")):
        assert settings.caixas_de_leitura == frozenset()
        assert settings.caixas_de_atendimento == frozenset()


@pytest.mark.parametrize("errada", ["todas", "*", "62;70", "0", "-1", "6 2", "62,x", "٦", "1" * 10])
def test_lista_de_caixas_invalida_nao_sobe_e_diz_qual(errada):
    for campo in ("chatwoot_caixas", "chatwoot_caixas_atendimento"):
        with pytest.raises(ValidationError, match=f"(?m)^{campo}$\n.*números inteiros"):
            Settings(database_url="postgresql://u:s@h/db", **{campo: errada})


def test_leitura_e_atendimento_sao_listas_separadas(monkeypatch):
    monkeypatch.setenv("ATHENA_DATABASE_URL", "postgresql://u:s@h/db")
    monkeypatch.setenv("ATHENA_CHATWOOT_CAIXAS", " 62, 999999999,62,")
    monkeypatch.setenv("ATHENA_CHATWOOT_CAIXAS_ATENDIMENTO", "999999999")

    assert Settings().caixas_de_leitura == {62, 999999999}
    assert Settings().caixas_de_atendimento == {999999999}


def test_atendimento_fora_da_leitura_nao_sobe():
    for leitura in ("", "70"):
        with pytest.raises(ValidationError, match="ATHENA_CHATWOOT_CAIXAS_ATENDIMENTO"):
            com_caixas(leitura, "62")


def test_conta_proibida_no_chatwoot_nao_sobe(monkeypatch):
    monkeypatch.setenv("ATHENA_DATABASE_URL", "postgresql://u:s@h/db")
    for conta in ("2", " 02 "):
        monkeypatch.setenv("ATHENA_CHATWOOT_CONTA", conta)
        with pytest.raises(ValidationError, match="conta proibida"):
            Settings()


def linhas_do_documento() -> dict[str, list[str]]:
    documento = (RAIZ / "docs" / "variaveis.md").read_text(encoding="utf-8")
    linhas = re.findall(r"^\| `([A-Z0-9_]+)` \|(.+)\|$", documento, re.M)
    return {nome: [coluna.strip() for coluna in resto.split("|")] for nome, resto in linhas}


def exemplo() -> dict[str, str]:
    texto = (RAIZ / ".env.example").read_text(encoding="utf-8")
    return dict(re.findall(r"^([A-Z0-9_]+)=(.*)$", texto, re.M))


def test_documento_e_exemplo_trazem_todas_as_variaveis():
    nomes = {Settings.nome_da_variavel(campo) for campo in Settings.model_fields}
    nomes |= {"AGNO_TELEMETRY", "ATHENA_TEST_DATABASE_URL"}

    assert set(linhas_do_documento()) == nomes
    assert set(exemplo()) == nomes - {"AWS_PROFILE"}
    assert all(len(c) == 5 and all(c) for c in linhas_do_documento().values())


def test_documento_marca_as_obrigatorias_de_cada_servico():
    linhas = linhas_do_documento()
    exigidas = {"ATHENA_AMBIENTE", "ATHENA_DATABASE_URL"}
    for papel, campos in OBRIGATORIAS_PRODUCAO.items():
        for nome in map(Settings.nome_da_variavel, campos):
            exigidas.add(nome)
            assert papel in linhas[nome][1], (papel, nome)

    assert {nome for nome, colunas in linhas.items() if colunas[2] == "Sim"} == exigidas


def test_exemplo_nao_traz_valor_de_segredo():
    segredos = {
        Settings.nome_da_variavel(campo)
        for campo, info in Settings.model_fields.items()
        if not info.repr and campo != "database_url"
    }

    assert "ATHENA_SMTP_SENHA" in segredos
    assert [nome for nome in segredos if exemplo()[nome].strip()] == []
