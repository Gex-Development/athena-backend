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


@pytest.mark.parametrize(
    "criterios",
    [{"a": "A", "indefinido": "?"}, {f"o{i}": "x" for i in range(254)} | {"outro": "x"}],
)
def test_choice_valido(criterios):
    assert Pergunta.model_validate(pergunta(criterios=criterios)).opcoes() == set(criterios)


@pytest.mark.parametrize("niveis", [2, 10])
def test_score_numera_os_niveis_como_o_jev(niveis):
    lida = Pergunta.model_validate(
        pergunta(tipo="score", criterios=[f"n{i}" for i in range(niveis)])
    )

    assert lida.opcoes() == {str(i) for i in range(niveis)}


@pytest.mark.parametrize(
    ("mudancas", "motivo"),
    [
        ({"criterios": {"a": "A", "b": "B"}}, "outro ou indefinido"),
        ({"criterios": {f"o{i}": "x" for i in range(255)} | {"outro": "x"}}, "255"),
        ({"criterios": {"Outro": "x", "outro": "y"}}, "repetidas"),
        ({"criterios": ["a", "b"]}, "mapa"),
        ({"criterios": {"a": " ", "outro": "x"}}, "sem descrição"),
        ({"tipo": "noul", "criterios": {"true": "s", "talvez": "t"}}, "true e false"),
        ({"tipo": "score", "criterios": ["um"]}, "níveis"),
        ({"tipo": "score", "criterios": [f"n{i}" for i in range(11)]}, "níveis"),
        ({"tipo": "score"}, "níveis"),
        ({"cortes": {"alto": 0.6, "baixo": 0.8}}, "menor"),
        ({"exemplos_fronteira": [{"texto": "t", "esperado": "z"}]}, "fora das opções"),
        ({"meta_acuracia": 1.2}, "less than or equal"),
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


def test_junta_todos_os_erros_e_acha_codigo_repetido_entre_arquivos(tmp_path):
    gravar(tmp_path, "bloco_a_1.yaml", [pergunta(), pergunta(codigo="X2", criterios={"a": "A"})])
    gravar(tmp_path, "bloco_a_2.yaml", [pergunta()])

    with pytest.raises(CatalogoInvalido) as falha:
        ler_perguntas(tmp_path)

    assert len(falha.value.erros) == 2
    assert "bloco_a_1.yaml, pergunta 2" in falha.value.erros[0]
    assert "X1 repetido" in falha.value.erros[1]


@pytest.mark.parametrize(
    ("conteudo", "motivo"),
    [
        ("- cortes: *id001", "YAML inválido"),
        ("so texto", "falta a lista"),
        ("outra: 1", "falta a lista"),
        ("[]", "nenhuma pergunta"),
    ],
)
def test_arquivo_que_nao_serve_e_recusado(tmp_path, conteudo, motivo):
    gravar(tmp_path, "bloco_a.yaml", conteudo)

    with pytest.raises(CatalogoInvalido, match=motivo):
        ler_perguntas(tmp_path)


@pytest.mark.parametrize("manifesto", [None, {"versao": "v8"}, "texto", ""])
def test_sem_manifesto_da_versao_o_catalogo_nao_carrega(tmp_path, manifesto):
    pasta = tmp_path / "v9"
    gravar(pasta, "bloco_a.yaml", [pergunta()])
    if manifesto is not None:
        gravar(pasta, "manifesto.yaml", manifesto)

    with pytest.raises(CatalogoInvalido, match="manifesto"):
        carregar("v9", tmp_path)
