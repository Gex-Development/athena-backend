import pytest
import yaml
from pydantic import ValidationError

from athena.sensor.catalogo import CatalogoInvalido, Pergunta, carregar, ler_perguntas


def pergunta(**mudancas) -> dict:
    return {
        "codigo": "X1",
        "bloco": "A_cliente",
        "tipo": "choice",
        "instrucao": "Which?",
        "criterios": {"a": "A", "outro": "Other"},
        "cortes": {"alto": 0.85, "baixo": 0.65},
        "meta_acuracia": 0.95,
    } | mudancas


def gravar(pasta, nome, conteudo):
    pasta.mkdir(exist_ok=True)
    texto = conteudo if isinstance(conteudo, str) else yaml.safe_dump(conteudo)
    (pasta / nome).write_text(texto, encoding="utf-8")


def test_noul_aceita_true_e_false_sem_aspas():
    lida = Pergunta.model_validate(
        pergunta(
            tipo="noul",
            criterios={True: "yes", False: "no"},
            exemplos_fronteira=[{"texto": "t", "esperado": True}],
        )
    )

    assert lida.opcoes() == {"true", "false"}
    assert lida.para_jev().criterios == {"true": "yes", "false": "no"}


def test_choice_aceita_255_opcoes_com_saida_indefinido():
    criterios = {f"o{i}": "x" for i in range(254)} | {"indefinido": "?"}

    assert Pergunta.model_validate(pergunta(criterios=criterios)).opcoes() == set(criterios)


def test_score_numera_os_niveis_como_o_jev():
    lida = Pergunta.model_validate(pergunta(tipo="score", criterios=[f"n{i}" for i in range(10)]))

    assert lida.opcoes() == {str(i) for i in range(10)}


@pytest.mark.parametrize(
    ("mudancas", "motivo"),
    [
        ({"criterios": {"a": "A", "b": "B"}}, "outro ou indefinido"),
        ({"criterios": {f"o{i}": "x" for i in range(255)} | {"outro": "x"}}, "255"),
        ({"criterios": {"Outro": "x", "outro": "y"}}, "repetidas"),
        ({"criterios": {1: "x", "1": "y", "outro": "z"}}, "repetidas"),
        ({"criterios": ["a", "b"]}, "mapa"),
        ({"criterios": {"a": " ", "outro": "x"}}, "sem descrição"),
        ({"tipo": "noul", "criterios": {"true": "s", "talvez": "t"}}, "true e false"),
        ({"tipo": "score", "criterios": ["um"]}, "níveis"),
        ({"tipo": "score", "criterios": [f"n{i}" for i in range(11)]}, "níveis"),
        ({"cortes": {"alto": 0.6, "baixo": 0.8}}, "menor"),
        ({"exemplos_fronteira": [{"texto": "t", "esperado": "z"}]}, "fora das opções"),
        ({"campo_novo": 1}, "Extra inputs"),
    ],
)
def test_pergunta_invalida_e_recusada(mudancas, motivo):
    with pytest.raises(ValidationError, match=motivo):
        Pergunta.model_validate(pergunta(**mudancas))


def test_le_os_blocos_em_ordem_e_filtra_por_bloco(tmp_path):
    pasta = tmp_path / "v9"
    gravar(pasta, "manifesto.yaml", {"versao": "v9"})
    gravar(pasta, "bloco_a_2.yaml", [pergunta(codigo="A2")])
    gravar(pasta, "bloco_a_1.yaml", {"perguntas": [pergunta(codigo="A1")]})
    gravar(pasta, "bloco_b.yaml", [pergunta(codigo="B1", bloco="B_agente")])

    catalogo = carregar("v9", tmp_path)

    assert list(catalogo.perguntas) == ["A1", "A2", "B1"]
    assert list(catalogo.bloco("B_agente")) == ["B1"]


def test_junta_os_erros_de_todos_os_arquivos_com_o_campo(tmp_path):
    gravar(tmp_path, "bloco_a_1.yaml", [pergunta(), {"codigo": "X2"}])
    gravar(tmp_path, "bloco_a_2.yaml", "a: [")
    gravar(tmp_path, "bloco_a_3.yaml", [pergunta()])
    gravar(tmp_path, "bloco-c.yaml", [pergunta()])

    with pytest.raises(CatalogoInvalido) as falha:
        ler_perguntas(tmp_path)

    erros = falha.value.erros
    assert erros[0] == "bloco-c.yaml: arquivo desconhecido"
    assert "bloco_a_1.yaml, pergunta 2, bloco: Field required" in erros
    assert "bloco_a_2.yaml, linha 1: YAML inválido" in erros
    assert erros[-1] == "bloco_a_3.yaml, pergunta 1: código X1 repetido"


@pytest.mark.parametrize(
    ("conteudo", "motivo"),
    [
        ("- cortes: *id001", "linha 1: YAML inválido"),
        ("so texto", "falta a lista"),
        ("[]", "nenhuma pergunta"),
    ],
)
def test_arquivo_que_nao_serve_e_recusado(tmp_path, conteudo, motivo):
    gravar(tmp_path, "bloco_a.yaml", conteudo)

    with pytest.raises(CatalogoInvalido, match=motivo):
        ler_perguntas(tmp_path)


@pytest.mark.parametrize("manifesto", [None, {"versao": "v8"}, "texto", "", "a: ["])
def test_sem_manifesto_da_versao_o_catalogo_nao_carrega(tmp_path, manifesto):
    pasta = tmp_path / "v9"
    gravar(pasta, "bloco_a.yaml", [pergunta()])
    if manifesto is not None:
        gravar(pasta, "manifesto.yaml", manifesto)

    with pytest.raises(CatalogoInvalido, match="manifesto"):
        carregar("v9", tmp_path)
