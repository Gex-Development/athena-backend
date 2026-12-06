from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any

import httpx
from agno.tools.function import Function
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    StringConstraints,
    ValidationError,
)
from sqlalchemy import Engine

from athena.agentes import regras
from athena.agentes.carga import MAX_MENSAGENS, canal_da, falas_de
from athena.agentes.ligacoes import criar_sensor
from athena.agentes.medidor import medido
from athena.agentes.modelos import Avaliacao, Irritacao, SaidaOferta
from athena.agentes.pedido import Fontes
from athena.config.painel import campo_com_erro
from athena.config.settings import Settings
from athena.conhecimento.regras import secoes_atuais
from athena.eventos.medicao import Medicao, Passo, gravar_medicao
from athena.ferramentas import conteudo
from athena.ferramentas.banco import ferramentas_do_banco
from athena.ferramentas.banco_localizar import ferramenta_de_localizar
from athena.ferramentas.calendario import calendario_eua
from athena.ferramentas.chatwoot.leitura import ClienteLeitura
from athena.ferramentas.chatwoot.registro import ferramentas_chatwoot
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo
from athena.ferramentas.classificar import classificar_conversa
from athena.ferramentas.conhecimento import buscar_conhecimento, com_abertas
from athena.ferramentas.contratos import (
    Canal,
    Classificacao,
    Confianca,
    EntradaBuscaPedido,
    EntradaChecagem,
    EntradaClassificacao,
    EntradaConhecimento,
    EntradaFicha,
    EntradaRastreio,
    FichaPedido,
    Modelo,
)
from athena.ferramentas.ficha import (
    codigos_do_pedido,
    grupos_do_codigo,
    lake_ficha_pedido,
    montar_ficha,
)
from athena.ferramentas.pedidos import lake_buscar_pedido
from athena.ferramentas.planilhas import buscar, ficha, ler, listar, produto
from athena.ferramentas.planilhas.acervo import Acervo, acervo_de
from athena.ferramentas.rastreio import lake_rastreio
from athena.ferramentas.registro import ErroEntrada, Ferramenta, funcao_do_agno
from athena.ferramentas.regras import CELULA_POR_MOTIVO, checar_resposta
from athena.ferramentas.sinais import medir_irritacao
from athena.identificacao.janela import NOVA_YORK, normalizar_codigo
from athena.identificacao.pedidos import FontePedidos
from athena.lake.executor import ExecutorAthena
from athena.sensor.consulta import Sensor

SEM_LAKE = "O lake ainda não está conectado. Avise o analista e não invente o pedido."
SEM_CONVERSA = "Não achei essa conversa nas caixas liberadas."
SEM_MENSAGEM = "Essa conversa não tem mensagem pública."
SEM_PEDIDO = "Não achei um pedido só com esse código. Confira o código e a plataforma."
DE_VARIOS = "Esse código não é de um pedido só. Informe o código do pedido que o cliente cita."


def motivo_do_catalogo(motivo: str) -> str:
    if motivo not in CELULA_POR_MOTIVO:
        raise ValueError("motivo fora do catálogo")
    return motivo


Motivo = Annotated[
    str, AfterValidator(motivo_do_catalogo), Field(json_schema_extra={"enum": [*CELULA_POR_MOTIVO]})
]

Plataforma = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, min_length=1)]


class Argumentos(Modelo):
    model_config = ConfigDict(extra="forbid")


class DaConversa(Argumentos):
    conversa: int = Field(gt=0, description="Número da conversa no Chatwoot.")


class DoPedido(Argumentos):
    codigo: str = Field(min_length=1, description="Código do pedido, como o cliente citou.")
    plataforma: Plataforma | None = Field(default=None, description="Plataforma da venda.")


class DoEnvio(Argumentos):
    codigo: str = Field(min_length=1, description="Código do pedido.")
    plataforma: Plataforma = Field(description="Plataforma da venda.")


class DaBusca(Argumentos):
    email: str | None = Field(default=None, description="E-mail do cliente.")
    telefone: str | None = Field(default=None, description="Telefone do cliente.")
    codigo: str | None = Field(default=None, description="Código do pedido.")


class DaPergunta(Argumentos):
    pergunta: str = Field(default="", description="O que procurar nos Padrões GEX.")
    secoes: list[str] = Field(
        default_factory=list,
        max_length=6,
        description="Títulos (ou parte deles) das seções dos Padrões GEX a abrir.",
    )
    motivo: Motivo | None = Field(default=None, description="Motivo do contato.")
    anterior: str = Field(
        default="", description="A pergunta anterior do analista, quando esta depende dela."
    )


class DoRisco(Argumentos):
    motivo: Motivo
    irritacao: int = Field(ge=1, le=5, description="De 1 (calmo) a 5 (furioso).")
    minutos_sem_resposta: float = Field(
        default=0, ge=0, description="Minutos que o cliente espera sem resposta."
    )
    codigo: str | None = Field(default=None, description="Código do pedido, quando houver.")
    plataforma: Plataforma | None = Field(default=None, description="Plataforma da venda.")


class DaOferta(DoPedido):
    motivo: Motivo
    irritacao: int = Field(default=1, ge=1, le=5, description="De 1 (calmo) a 5 (furioso).")
    recusas_anteriores: int | None = Field(
        default=None, ge=0, description="Ofertas já recusadas; vazio quando não se sabe."
    )


class DoTexto(Argumentos):
    texto: str = Field(min_length=1, description="Texto que iria ao cliente.")
    canal: Canal
    oferta: DaOferta | None = Field(default=None, description="A oferta que o texto cita.")


class DoCalendario(Argumentos):
    data_inicio: str | None = Field(
        default=None,
        description="Data de partida no formato AAAA-MM-DD (aprovação ou compra do pedido, ou "
        "último evento).",
    )
    dias_uteis: int | None = Field(
        default=None,
        description="Prazo em dias úteis, de 1 a 60 (o informado pela transportadora), para "
        "calcular a data-limite.",
    )
    transportadora: str | None = Field(
        default=None,
        description="Nome da transportadora (USPS fecha em todos os feriados federais; as "
        "demais, nos 6 grandes).",
    )


def calendario(entrada: DoCalendario) -> BaseModel:
    return RootModel[dict[str, Any]](calendario_eua(**entrada.model_dump()))


def sem_referencia(valor: Any, definicoes: Mapping[str, Any]) -> Any:
    if isinstance(valor, list):
        return [sem_referencia(item, definicoes) for item in valor]
    if not isinstance(valor, dict):
        return valor
    if caminho := valor.get("$ref"):
        valor = definicoes[caminho.rpartition("/")[2]] | {k: v for k, v in valor.items()}
    limpo = {k: v for k, v in valor.items() if k not in ("$ref", "$defs") and v is not None}
    return {k: sem_referencia(v, definicoes) for k, v in limpo.items()}


def ferramenta[A: Argumentos](
    nome: str, descricao: str, modelo: type[A], usar: Callable[[A], BaseModel]
) -> Ferramenta:
    esquema = modelo.model_json_schema()
    limpo = sem_referencia(esquema, esquema.get("$defs", {}))

    def executar(argumentos: Mapping[str, Any]) -> Mapping[str, Any]:
        try:
            entrada = modelo.model_validate(dict(argumentos))
        except ValidationError as falha:
            campos = sorted({campo_com_erro(modelo, erro["loc"]) for erro in falha.errors()})
            raise ErroEntrada(f"Dados inválidos: {', '.join(campos)}.") from None
        return usar(entrada).model_dump(mode="json")

    obrigatorias = tuple(limpo.get("required", ()))
    return Ferramenta(nome, descricao, limpo["properties"], executar, obrigatorias)


@dataclass(frozen=True)
class Caixa:
    engine: Engine
    fontes: Fontes
    sensor: Sensor = field(repr=False)
    leitor: ClienteLeitura | None = field(default=None, repr=False)
    acervo: Acervo | None = field(default=None, repr=False)
    caixas_sms: frozenset[int] = frozenset()

    def pedidos(self) -> FontePedidos:
        if self.fontes.pedidos is None:
            raise ErroEntrada(SEM_LAKE)
        return self.fontes.pedidos

    def medir[T](self, conversa: int, usar: Callable[[Sensor], T]) -> T:
        versao = self.sensor.catalogo.versao
        medicao = Medicao(passo=Passo.CHAT, versao_catalogo=versao, conversa_id=conversa)
        try:
            with medicao:
                return usar(medido(self.sensor, medicao))
        finally:
            gravar_medicao(self.engine, medicao)

    def conversa(self, numero: int) -> EntradaClassificacao:
        prazo = Prazo()
        achada = self.leitor.conversa(numero, prazo) if self.leitor else None
        if self.leitor is None or achada is None:
            raise ErroEntrada(SEM_CONVERSA)
        falas = falas_de(self.leitor.mensagens(achada, MAX_MENSAGENS, prazo).itens)
        if not falas:
            raise ErroEntrada(SEM_MENSAGEM)
        canal = canal_da(achada, self.caixas_sms)
        return EntradaClassificacao(conversa_id=numero, canal=canal, falas=falas)

    def classificar(self, entrada: DaConversa) -> BaseModel:
        lida = self.conversa(entrada.conversa)
        return self.medir(entrada.conversa, lambda sensor: classificar_conversa(lida, sensor))

    def irritacao(self, entrada: DaConversa) -> BaseModel:
        lida = self.conversa(entrada.conversa)
        return self.medir(entrada.conversa, lambda sensor: medir_irritacao(lida, sensor))

    def buscar(self, entrada: DaBusca) -> BaseModel:
        fonte = self.pedidos()
        if not any((valor or "").strip() for valor in entrada.model_dump().values()):
            raise ErroEntrada("Informe e-mail, telefone ou código.")
        busca = EntradaBuscaPedido(**entrada.model_dump())
        return lake_buscar_pedido(busca, fonte, datetime.now(UTC))

    def ficha(self, entrada: DoPedido) -> BaseModel:
        pedido = EntradaFicha(codigo=entrada.codigo, plataforma=entrada.plataforma)
        return lake_ficha_pedido(pedido, self.pedidos())

    def unico(self, codigo: str, plataforma: str | None) -> tuple[FichaPedido, set[str]]:
        pedido = EntradaFicha(codigo=codigo, plataforma=plataforma)
        grupos = grupos_do_codigo(pedido, self.pedidos())
        if len(grupos) != 1:
            raise ErroEntrada(SEM_PEDIDO)
        ficha = montar_ficha(grupos[0], normalizar_codigo(codigo))
        return ficha, codigos_do_pedido(grupos[0])

    def rastreio(self, entrada: DoEnvio) -> BaseModel:
        if self.fontes.rastreios is None:
            raise ErroEntrada(SEM_LAKE)
        pedido = EntradaRastreio(codigo=entrada.codigo, plataforma=entrada.plataforma)
        return lake_rastreio(pedido, self.fontes.rastreios)

    def classe(self, motivo: str) -> Classificacao:
        versao = self.sensor.catalogo.versao
        return Classificacao(motivo=motivo, confianca=Confianca.ALTA, versao_catalogo=versao)

    def avaliar(
        self, motivo: str, ficha: FichaPedido | None, irritacao: int, espera: float = 0
    ) -> Avaliacao:
        medida = Irritacao(irritacao=irritacao, confianca=Confianca.ALTA)
        return regras.avaliar(self.classe(motivo), ficha, medida, espera)

    def risco(self, entrada: DoRisco) -> BaseModel:
        ficha = self.unico(entrada.codigo, entrada.plataforma)[0] if entrada.codigo else None
        espera = entrada.minutos_sem_resposta
        return self.avaliar(entrada.motivo, ficha, entrada.irritacao, espera).risco

    def oferta(self, entrada: DaOferta) -> SaidaOferta:
        ficha, codigos = self.unico(entrada.codigo, entrada.plataforma)
        if ficha.codigo not in codigos:
            raise ErroEntrada(DE_VARIOS)
        avaliacao = self.avaliar(entrada.motivo, ficha, entrada.irritacao)
        recusas = entrada.recusas_anteriores
        motivo, hoje = self.classe(entrada.motivo), datetime.now(NOVA_YORK).date()
        saida = regras.escolher_oferta(motivo, avaliacao, ficha, recusas, hoje)
        if saida.oferta is None:
            return saida
        humano = len(codigos) > 1 or regras.oferta_de_uma_pessoa(saida.oferta)
        return SaidaOferta(oferta=saida.oferta.model_copy(update={"precisa_humano": humano}))

    def checagem(self, entrada: DoTexto) -> BaseModel:
        pedido, ficha, oferta = entrada.oferta, None, None
        if pedido:
            ficha, _ = self.unico(pedido.codigo, pedido.plataforma)
            oferta = self.oferta(pedido).oferta
        return checar_resposta(
            EntradaChecagem(texto=entrada.texto, canal=entrada.canal, oferta=oferta, ficha=ficha)
        )

    def conhecimento(self, entrada: DaPergunta) -> BaseModel:
        pedido = EntradaConhecimento(
            pergunta=entrada.pergunta, motivo=entrada.motivo, anterior=entrada.anterior
        )
        secoes = secoes_atuais(self.engine)
        return com_abertas(buscar_conhecimento(pedido, secoes), entrada.secoes, secoes)

    def com_ia(self) -> list[Ferramenta]:
        if self.leitor is None or not self.sensor.chave:
            return []
        return [
            ferramenta(
                "classificar_conversa",
                "Lê uma conversa do Chatwoot pelo número e devolve o motivo, o submotivo e a "
                "confiança. Com confiança diferente de alta, o motivo é só um palpite.",
                DaConversa,
                self.classificar,
            ),
            ferramenta(
                "medir_irritacao",
                "Mede a irritação do cliente, de 1 a 5, na última mensagem da conversa.",
                DaConversa,
                self.irritacao,
            ),
        ]

    def ferramentas(self) -> list[Ferramenta]:
        return [
            *self.com_ia(),
            ferramenta(
                "lake_buscar_pedido",
                "Busca os pedidos do cliente por e-mail, telefone ou código. Só trate como "
                "certo o pedido com permite_automatico verdadeiro.",
                DaBusca,
                self.buscar,
            ),
            ferramenta(
                "lake_ficha_pedido",
                "Valores, estornos, disputa e garantia de um pedido.",
                DoPedido,
                self.ficha,
            ),
            ferramenta("lake_rastreio", "Envios de um pedido.", DoEnvio, self.rastreio),
            ferramenta(
                "calcular_risco",
                "Risco de 0 a 1, prioridade de P0 a P3, célula e fatores lidos e sem leitura.",
                DoRisco,
                self.risco,
            ),
            ferramenta(
                "buscar_conhecimento",
                "Até 3 trechos dos Padrões GEX sobre um assunto ou pelos títulos das seções. "
                "Sem nada achado, ou com título que não abriu (nao_abertas), devolve os "
                "títulos disponíveis. Seção achada que não coube volta em cortadas: abra "
                "em outra chamada.",
                DaPergunta,
                self.conhecimento,
            ),
            ferramenta(
                "definir_oferta",
                "Oferta pela tabela. Nunca calcule por fora. Com precisa_humano verdadeiro, ou "
                "pedido sem permite_automatico verdadeiro na busca, a decisão é do analista.",
                DaOferta,
                self.oferta,
            ),
            ferramenta(
                "checar_resposta",
                "Confere um texto antes de ir ao cliente: jargão, tamanho do SMS e valores em "
                "dólar. Só aceita valor do pedido e da oferta informada.",
                DoTexto,
                self.checagem,
            ),
            conteudo.ferramenta(self.acervo.no_drive if self.acervo else None),
            ferramenta(
                "calendario_eua",
                "Calendário dos EUA para prazos de envio, calculado em código (use SEMPRE para "
                "qualquer conta de data): hoje nos EUA, feriados federais perto de hoje e quem "
                "fecha em cada um, dias úteis desde uma data e a data-limite de um prazo em dias "
                "úteis para a transportadora.",
                DoCalendario,
                calendario,
            ),
            *(ferramentas_chatwoot(self.leitor) if self.leitor else ()),
        ]


def das_planilhas(acervo: Acervo) -> list[Ferramenta]:
    return [modulo.ferramenta(acervo) for modulo in (listar, buscar, produto, ficha, ler)]


def funcoes_do_atendimento(
    settings: Settings,
    engine: Engine,
    fontes: Fontes | None = None,
    ia: httpx.Client | None = None,
    chatwoot: httpx.Client | None = None,
    lake: ExecutorAthena | None = None,
    planilhas: httpx.Client | None = None,
) -> list[Function]:
    try:
        leitor = ClienteLeitura(settings, chatwoot) if settings.caixas_de_leitura else None
    except FalhaChatwoot:
        leitor = None
    sensor = criar_sensor(engine, (settings.openrouter_api_key or "").strip() or None, ia)
    acervo = acervo_de(settings, engine, planilhas)
    caixa = Caixa(engine, fontes or Fontes(), sensor, leitor, acervo, settings.caixas_de_sms)
    banco = [*ferramentas_do_banco(lake), ferramenta_de_localizar(lake)] if lake else []
    prontas = [*caixa.ferramentas(), *banco, *(das_planilhas(acervo) if acervo else ())]
    return [funcao_do_agno(pronta) for pronta in prontas]
