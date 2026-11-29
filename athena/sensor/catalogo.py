import json
import re
import unicodedata
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from athena.sensor.faixas import Cortes, Tipo
from athena.sensor.marcas import PerguntaJev

VERSAO_CATALOGO = "v3.4"
DIR_CATALOGO = Path(__file__).resolve().parents[2] / "catalogo"
OPCOES_DE_SAIDA = {"outro", "indefinido"}
MAX_OPCOES = 255
NIVEIS = (2, 10)
CONHECIDO = re.compile(r"(?:manifesto|(?:bloco|taxonomia)_\w+)\.yaml").fullmatch


class CatalogoInvalido(Exception):
    def __init__(self, erros: list[str]) -> None:
        super().__init__("; ".join(erros))
        self.erros = erros


def texto_do_yaml(valor: Any) -> Any:
    if isinstance(valor, bool):
        return str(valor).lower()
    return str(valor) if isinstance(valor, int) else valor


def sem_espaco_extra(texto: str) -> str:
    return " ".join(texto.split())


class Exemplo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    texto: str
    esperado: str
    motivo: str | None = None

    @field_validator("esperado", mode="before")
    @classmethod
    def esperado_em_texto(cls, valor: Any) -> Any:
        return texto_do_yaml(valor)


class Pergunta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    codigo: str = Field(min_length=1, max_length=64)
    bloco: Literal["A_cliente", "B_agente", "C_fechamento"]
    tipo: Tipo
    instrucao: str = Field(min_length=1)
    criterios: dict[str, str] | list[str]
    exemplos_fronteira: list[Exemplo] = []
    cortes: Cortes
    meta_acuracia: float = Field(gt=0, le=1)
    status: Literal["em_certificacao", "certificada"] = "em_certificacao"
    alimenta: list[str] = []

    @field_validator("criterios", mode="before")
    @classmethod
    def chaves_em_texto(cls, valor: Any) -> Any:
        if isinstance(valor, Mapping):
            lidas = {texto_do_yaml(chave): criterio for chave, criterio in valor.items()}
            if len(lidas) != len(valor):
                raise ValueError("há opções repetidas")
            return lidas
        return valor

    @model_validator(mode="after")
    def regras_do_tipo(self) -> Self:
        criterios = self.criterios
        if self.tipo == "score":
            if not isinstance(criterios, list) or not NIVEIS[0] <= len(criterios) <= NIVEIS[1]:
                raise ValueError("score precisa de uma lista de 2 a 10 níveis")
        elif not isinstance(criterios, dict):
            raise ValueError(f"{self.tipo} precisa de um mapa de opções")
        elif self.tipo == "noul" and set(criterios) != {"true", "false"}:
            raise ValueError("noul precisa exatamente das opções true e false")
        elif self.tipo == "choice":
            self.conferir_opcoes(criterios)
        textos = criterios.values() if isinstance(criterios, dict) else criterios
        if not all(texto.strip() for texto in textos):
            raise ValueError("há opção sem descrição")
        if any(exemplo.esperado not in self.opcoes() for exemplo in self.exemplos_fronteira):
            raise ValueError("há exemplo com esperado fora das opções")
        return self

    def conferir_opcoes(self, criterios: dict[str, str]) -> None:
        if len(criterios) > MAX_OPCOES:
            raise ValueError(f"choice aceita até {MAX_OPCOES} opções")
        if not OPCOES_DE_SAIDA & set(criterios):
            raise ValueError("choice precisa da opção outro ou indefinido")
        if len({opcao.strip().lower() for opcao in criterios}) != len(criterios):
            raise ValueError("há opções repetidas")

    def opcoes(self) -> set[str]:
        return self.para_jev().opcoes

    def para_jev(self) -> PerguntaJev:
        return PerguntaJev(self.tipo, self.instrucao, self.criterios)

    def assinatura(self) -> str:
        if isinstance(self.criterios, dict):
            opcoes = sorted([o, sem_espaco_extra(c)] for o, c in self.criterios.items())
        else:
            opcoes = [sem_espaco_extra(nivel) for nivel in self.criterios]
        partes = json.dumps([self.tipo, sem_espaco_extra(self.instrucao), opcoes])
        return sha256(partes.encode()).hexdigest()


def ler_yaml(arquivo: Path) -> Any:
    try:
        return yaml.safe_load(arquivo.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as falha:
        marca = getattr(falha, "problem_mark", None)
        local = f"{arquivo.name}, linha {marca.line + 1}" if marca else arquivo.name
        raise CatalogoInvalido([f"{local}: YAML inválido"]) from falha


def ler_lista(arquivo: Path, campo: str) -> list[Any]:
    dados = ler_yaml(arquivo)
    lista = dados.get(campo) if isinstance(dados, dict) else dados
    if not isinstance(lista, list):
        raise CatalogoInvalido([f"{arquivo.name}: falta a lista {campo}"])
    return lista


def validar(item: Any, local: str) -> Pergunta:
    try:
        return Pergunta.model_validate(item)
    except ValidationError as falha:
        erros = [
            f"{local}, {'.'.join(map(str, e['loc'])) or 'pergunta'}: {e['msg']}"
            for e in falha.errors(include_input=False)
        ]
        raise CatalogoInvalido(erros) from falha


def ler_perguntas(pasta: Path) -> dict[str, Pergunta]:
    perguntas: dict[str, Pergunta] = {}
    erros = [f"{a.name}: arquivo desconhecido" for a in pasta.iterdir() if not CONHECIDO(a.name)]
    for arquivo in sorted(pasta.glob("bloco_*.yaml")):
        try:
            itens = ler_lista(arquivo, "perguntas")
        except CatalogoInvalido as falha:
            erros += falha.erros
            continue
        for posicao, item in enumerate(itens, start=1):
            local = f"{arquivo.name}, pergunta {posicao}"
            try:
                pergunta = validar(item, local)
            except CatalogoInvalido as falha:
                erros += falha.erros
                continue
            if pergunta.codigo in perguntas:
                erros.append(f"{local}: código {pergunta.codigo} repetido")
            perguntas[pergunta.codigo] = pergunta
    if not perguntas and not erros:
        erros.append(f"{pasta.name}: nenhuma pergunta encontrada")
    if erros:
        raise CatalogoInvalido(erros)
    return perguntas


class Submotivo(BaseModel):
    codigo: str = Field(min_length=1)
    nome: str = Field(min_length=1)

    @property
    def opcao(self) -> str:
        return "outro" if self.codigo == "outro" else self.nome


class Motivo(Submotivo):
    submotivos: list[Submotivo]

    @property
    def pergunta(self) -> str:
        sem_acento = unicodedata.normalize("NFKD", self.nome).encode("ascii", "ignore").decode()
        return "C2_" + re.sub(r"[^a-z0-9]+", "_", sem_acento.lower()).strip("_")


class Catalogo(BaseModel):
    versao: str
    perguntas: dict[str, Pergunta]
    motivos: list[Motivo]

    @model_validator(mode="after")
    def motivos_batem_com_as_perguntas(self) -> Self:
        for itens in (self.motivos, *(m.submotivos for m in self.motivos)):
            if len({i.codigo for i in itens}) != len(itens):
                raise ValueError("há código repetido na taxonomia")
        esperadas = {m.pergunta: {s.opcao for s in m.submotivos} for m in self.motivos}
        esperadas = {codigo: opcoes for codigo, opcoes in esperadas.items() if opcoes}
        esperadas["C1"] = {m.opcao for m in self.motivos}
        for codigo, opcoes in esperadas.items():
            if codigo not in self.perguntas or self.perguntas[codigo].opcoes() != opcoes:
                raise ValueError(f"{codigo} não bate com a taxonomia")
        if sobra := {c for c in self.perguntas if c.startswith("C2_")} - set(esperadas):
            raise ValueError(f"pergunta sem motivo na taxonomia: {', '.join(sorted(sobra))}")
        return self

    def bloco(self, nome: str) -> dict[str, Pergunta]:
        return {codigo: p for codigo, p in self.perguntas.items() if p.bloco == nome}

    def motivo(self, opcao: str) -> Motivo | None:
        return next((m for m in self.motivos if m.opcao == opcao), None)


def carregar(versao: str = VERSAO_CATALOGO, raiz: Path = DIR_CATALOGO) -> Catalogo:
    pasta = raiz / versao
    manifesto = pasta / "manifesto.yaml"
    if not manifesto.is_file():
        raise CatalogoInvalido([f"{versao}: falta o manifesto.yaml"])
    dados = ler_yaml(manifesto)
    if not isinstance(dados, dict) or str(dados.get("versao")) != versao:
        raise CatalogoInvalido([f"{versao}: a versão do manifesto não é a da pasta"])
    perguntas = ler_perguntas(pasta)
    motivos = [
        motivo
        for arquivo in sorted(pasta.glob("taxonomia_[1-9]_*.yaml"))
        for motivo in ler_lista(arquivo, "motivos")
    ]
    try:
        return Catalogo(versao=versao, perguntas=perguntas, motivos=motivos)
    except ValidationError as falha:
        erros = [f"taxonomia: {erro['msg']}" for erro in falha.errors(include_input=False)]
        raise CatalogoInvalido(erros) from falha
