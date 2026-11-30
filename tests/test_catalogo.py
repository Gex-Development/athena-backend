import pytest
import yaml
from pydantic import ValidationError

from athena.sensor.catalogo import CatalogoInvalido, Pergunta, carregar, ler_perguntas

FIXA = "abdbe3c296088bf1edcb9851c866d0ef5ae5d110e365b225165ddfb985b8d26b"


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


@pytest.mark.parametrize("niveis", [2, 10])
def test_score_de_2_a_10_niveis_e_aceito_e_numerado_como_o_jev(niveis):
    criterios = [f"n{i}" for i in range(niveis)]
    lida = Pergunta.model_validate(pergunta(tipo="score", criterios=criterios))

    assert lida.opcoes() == {str(i) for i in range(niveis)}


def assinatura(**mudancas):
    return Pergunta.model_validate(pergunta(**mudancas)).assinatura()


def test_assinatura_nao_muda_com_espaco_ordem_das_opcoes_bloco_cortes_meta_ou_exemplo():
    iguais = [
        {},
        {"instrucao": "  Which?\n"},
        {"criterios": {"outro": " Other", "a": "A\n"}},
        {"bloco": "B_agente", "meta_acuracia": 0.5, "cortes": {"alto": 0.9, "baixo": 0.1}},
        {"exemplos_fronteira": [{"texto": "t", "esperado": "a"}], "status": "certificada"},
    ]
    assert {assinatura(**mudancas) for mudancas in iguais} == {FIXA}


def test_assinatura_muda_com_o_texto_as_opcoes_e_a_escala():
    diferentes = [
        {},
        {"instrucao": "What?"},
        {"criterios": {"a": "B", "outro": "Other"}},
        {"criterios": {"b": "A", "outro": "Other"}},
        {"criterios": {"a": "A", "c": "C", "outro": "Other"}},
        {"criterios": {"true": "s", "false": "n", "outro": "o"}},
        {"tipo": "noul", "criterios": {"true": "s", "false": "n"}},
        {"tipo": "score", "criterios": ["a", "b"]},
        {"tipo": "score", "criterios": ["b", "a"]},
        {"tipo": "score", "criterios": ["a", "b", "c"]},
    ]
    assert len({assinatura(**mudancas) for mudancas in diferentes}) == len(diferentes)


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


def montar_v9(raiz, motivos):
    pasta = raiz / "v9"
    dor = {"Dor": "x", "outro": "y"}
    gravar(pasta, "manifesto.yaml", {"versao": "v9"})
    gravar(pasta, "bloco_a.yaml", {"perguntas": [pergunta(codigo="A1")]})
    gravar(pasta, "bloco_c_2.yaml", [pergunta(codigo="C2_saude", criterios=dor)])
    gravar(pasta, "bloco_c_1.yaml", [pergunta(codigo="C1", criterios={"Saúde": "x", "outro": "y"})])
    gravar(pasta, "taxonomia_1_motivos.yaml", {"motivos": motivos})


def motivo(codigo, nome, **submotivos):
    lista = [{"codigo": c, "nome": n} for c, n in submotivos.items()]
    return {"codigo": codigo, "nome": nome, "submotivos": lista}


OUTRO = motivo("outro", "Outro")


def test_le_os_arquivos_em_ordem_e_liga_a_opcao_ao_codigo(tmp_path):
    montar_v9(tmp_path, [motivo("saude", "Saúde", dor="Dor", outro="Outra queixa"), OUTRO])

    catalogo = carregar("v9", tmp_path)

    assert list(catalogo.bloco("A_cliente")) == ["A1", "C1", "C2_saude"]
    assert catalogo.bloco("B_agente") == {}
    saude = catalogo.motivo("Saúde")
    assert (saude.codigo, saude.pergunta) == ("saude", "C2_saude")
    assert [s.opcao for s in saude.submotivos] == ["Dor", "outro"]
    assert catalogo.motivo("outro").codigo == "outro"
    assert catalogo.motivo("inexistente") is None


@pytest.mark.parametrize(
    ("motivos", "recusa"),
    [
        ([OUTRO], "C1 não bate"),
        ([motivo("saude", "Saúde", dor="Dor"), OUTRO], "C2_saude não bate"),
        ([motivo("saude", "Saúde"), OUTRO], "sem motivo na taxonomia: C2_saude"),
        ([OUTRO, OUTRO], "código repetido"),
        ([motivo("saude", "", dor="Dor")], "at least 1 character"),
        ([{"codigo": "saude"}], "Field required"),
    ],
)
def test_taxonomia_que_nao_bate_com_as_perguntas_e_recusada(tmp_path, motivos, recusa):
    montar_v9(tmp_path, motivos)

    with pytest.raises(CatalogoInvalido, match=recusa):
        carregar("v9", tmp_path)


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
