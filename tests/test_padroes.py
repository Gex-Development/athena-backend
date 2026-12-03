import pytest

from athena.conhecimento.padroes import (
    Etiqueta,
    EtiquetasInvalidas,
    dividir,
    ler_etiquetas,
    padroes_etiquetados,
    secoes_dos_padroes,
)
from athena.ferramentas.contratos import Canal, Celula
from athena.sensor.catalogo import carregar

EXEMPLO = """# Título do arquivo
Introdução.
## Regras gerais
Regra um.
### Documento 7 de apoio
Curto.
## Vazia
## Diretrizes de atendimento
Como aplicar.
### Documento 1 — Manual
# 📚 Manual repetido
Descrição do manual.
## 🎯 Objetivo
Responder **bem**.
### A. Contexto
Primeiro.
### Documento 2 — Outro manual
Outra descrição.
### A. Contexto
Segundo.
"""


def test_divide_por_titulo_e_prefixa_o_documento_das_diretrizes():
    secoes = dividir(EXEMPLO)
    assert [s.titulo for s in secoes] == [
        "Regras gerais",
        "Documento 7 de apoio",
        "Diretrizes de atendimento",
        "Diretrizes · Documento 1 — Manual",
        "Diretrizes · Documento 1 · Objetivo",
        "Diretrizes · Documento 1 · A. Contexto",
        "Diretrizes · Documento 2 — Outro manual",
        "Diretrizes · Documento 2 · A. Contexto",
    ]
    assert dividir(EXEMPLO.replace("\n", "\r\n")) == secoes
    assert secoes[0].texto == "## Regras gerais\nRegra um."
    assert secoes[3].texto.endswith("Descrição do manual.")
    assert secoes[4].texto == "## 🎯 Objetivo\nResponder **bem**."


@pytest.mark.parametrize(
    "trecho",
    [
        "```\n## dentro\n```",
        "~~~\n## dentro\n~~~",
        "````\n```\n## dentro\n```\n````",
        "```\n~~~\n```py\n## dentro\n```",
        "```oi```",
        "##  \nResto.\n## 🎯",
    ],
)
def test_bloco_de_codigo_e_titulo_sem_nome_ficam_no_texto(trecho):
    secoes = dividir(f"## A\n{trecho}\n## B\nFim.")

    assert [s.titulo for s in secoes] == ["A", "B"]
    assert secoes[0].texto == f"## A\n{trecho}"


def test_titulo_sai_sem_emoji_e_sem_marcacao():
    secoes = dividir("## ⭐ ⏰ 👩‍💻 1️⃣ ~~A~~ **B** _C_ `D` [E](https://x.y) muda_de_ideia\nx")

    assert [s.titulo for s in secoes] == ["1 A B C D E muda_de_ideia"]


@pytest.mark.parametrize("markdown", ["", "Só texto.", "# Só o arquivo\nTexto.", "## Vazia\n\n"])
def test_sem_secao_com_texto_devolve_vazio(markdown):
    assert dividir(markdown) == ()


def test_padroes_publicados_tem_secoes_com_titulo_unico_e_texto():
    secoes = secoes_dos_padroes()
    textos = {s.titulo: s.texto for s in secoes}

    assert len(secoes) >= 30
    assert len(textos) == len(secoes)
    assert all(s.texto.startswith("##") for s in secoes)
    assert "janela de **60 dias**" in textos["Garantia de Satisfação e devolução"]
    assert any(t.startswith("Diretrizes · Documento 2 · D. Transparência") for t in textos)


def test_toda_secao_publicada_tem_etiqueta_com_motivo_do_catalogo():
    secoes = secoes_dos_padroes()
    motivos = [m.codigo for m in carregar().motivos]
    etiquetas = {secao.titulo: etiqueta for secao, etiqueta in padroes_etiquetados()}
    geral = {"motivos": "todos", "canais": "todos", "plataformas": "todas"}
    completo = {secao.titulo: geral for secao in secoes}

    assert list(etiquetas) == [secao.titulo for secao in secoes]
    assert all(e.motivos and set(e.motivos) <= set(motivos) for e in etiquetas.values())
    assert etiquetas["Saúde (cuidado obrigatório)"].motivos == ("saude",)
    assert etiquetas["Saúde (cuidado obrigatório)"].celulas == (Celula.RETENCAO,)
    assert etiquetas["SMS"].canais == (Canal.SMS,)
    assert ler_etiquetas(secoes, completo, motivos)[0][1] == Etiqueta(
        motivos=tuple(motivos),
        celulas=(Celula.SAC, Celula.RETENCAO, Celula.BKO),
        canais=tuple(Canal),
        plataformas=("todas",),
    )
    with pytest.raises(EtiquetasInvalidas, match="^SMS: seção sem etiqueta$"):
        ler_etiquetas(secoes, {t: e for t, e in completo.items() if t != "SMS"}, motivos)
    with pytest.raises(EtiquetasInvalidas, match="^SMS: motivos fora do catálogo: gripe$"):
        ler_etiquetas(secoes, completo | {"SMS": geral | {"motivos": ["saude", "gripe"]}}, motivos)
    with pytest.raises(EtiquetasInvalidas, match="^Sumiu: etiqueta sem seção$"):
        ler_etiquetas(secoes, completo | {"Sumiu": geral}, motivos)
