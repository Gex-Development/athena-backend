import logging
import re
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Literal

import httpx
from sqlalchemy import Engine

from athena.agentes.medidor import contar
from athena.agentes.modelos import PedidoDeTexto, Rascunho
from athena.agentes.regras import codigos_citados, codigos_de, oferta_de_uma_pessoa, pedido_incerto
from athena.conhecimento.padroes import Secao
from athena.conhecimento.regras import secoes_atuais
from athena.eventos.medicao import Medicao
from athena.ferramentas.conhecimento import achar
from athena.ferramentas.contratos import Canal, PedidoEncontrado, TrechoConhecimento
from athena.ferramentas.regras import limpar
from athena.fila import MAX_TENTATIVAS
from athena.ia.openrouter import ErroModelo, ErroTempo
from athena.ia.texto import TextoDoModelo
from athena.identificacao.janela import NOVA_YORK
from athena.redator.briefing import Briefing, PedidoDoBriefing
from athena.redator.conferencias import contar_marcas
from athena.redator.configuracao import RedatorIndisponivel, ler_configuracao_do_redator
from athena.redator.fatos import cortar
from athena.redator.identificadores import sem_identificadores
from athena.redator.oferta import valores_do_caso
from athena.redator.pedidos import NAO_PROCURADO
from athena.redator.redator import Escrever, Redacao, escrever_com, redigir
from athena.sensor import estado
from athena.sensor.catalogo import Catalogo

logger = logging.getLogger("athena.fluxo")

ASSINATURA = "[nome do analista]"
ESSENCIAIS = (
    "Padrão de rascunho para o cliente",
    "Regras de ouro",
    "Base da oferta de reembolso",
    "Ordem no primeiro contato",
    "Garantia de Satisfação e devolução",
    "Falhas críticas",
    "Estrutura Padronizada das Mensagens",
    "Padrões Principais de Mensagens",
    "A. Saudação Humanizada",
    "B. Empatia e Validação",
    "C. Valorização do Produto",
    "D. Transparência Estratégica",
    "E. A Oferta",
    "F. Call to Action",
)
PRIMEIRO_NOME = r"[A-ZÀ-ÖØ-Ý][a-zß-öø-ÿ]*(?:['’-][A-ZÀ-ÖØ-Ýa-zß-öø-ÿ][a-zß-öø-ÿ]+)*"
APRESENTACAO = re.compile(
    r"\b(?i:my name is|meu nome [ée]|me chamo|mi nombre es|me llamo)[ \t:,]+"
    rf"({PRIMEIRO_NOME})(?![\w'’-])"
)
NAO_E_NOME = frozenset(
    {"Not", "The", "This", "That", "And", "Is", "Mr", "Mrs", "Ms", "Miss", "Dr", "On", "In", "At"}
    | {"Under", "Please", "Hi", "Hello", "Thanks", "Spelled", "Em", "No", "Na", "Por", "Obrigado"}
    | {"Olá", "Hola", "Gracias"}
)
MAX_DO_CLIENTE = 12_000
COMECO_DA_MENSAGEM = 3_000
FIM_DA_MENSAGEM = 1_000
TRECHO_CORTADO = "[… trecho cortado …]"
ANTIGAS_CORTADAS = "[… mensagens antigas cortadas …]"
PRAZO_DA_FICHA = 13.0
NOME = re.compile(r"[^\W\d_]{2,}")
NAO = re.compile(r"\bno\b", re.I)
PORTUGUES = re.compile(
    r"(?<![\w.'’])os?(?![\w.'’])|\b(?:(?:meu|minha|seu|sua)s?|quero|queria|gostaria|preciso|estou"
    r"|onde|quando|n[ãa]o|cad[êe]|comprei|recebi|chegou|dinheiro|obrigad[oa]|voc[êe]s?|uma|mais"
    r"|ainda|j[áa]|foi|(?-i:[Ee]u)|em|pel[oa]|ol[áa]|oi|boa|bom|hoje|é)\b",
    re.I,
)
ESPANHOL = re.compile(
    r"\b(?i:quiero|quisiera|necesito|d[óo]nde|cu[áa]ndo|c[óo]mo|qué|dinero|hola|más|muy|todavía|con"
    r"|gracias|orden|usted(?:es)?|una|hoy|pero|lleg[óo]|recib(?:í|ido)|compré|estoy|buen[oa]s?)\b"
    r"|\b(?:el|la|los|las|del|en|es|su|y)\b(?! ?[A-ZÀ-Ý']|’)|\b[Mm]is?\b|\b[a-zà-ý]\w*ñ|[¿¡]"
)
DOS_DOIS = re.compile(
    r"\b(?:pedido|está|que|para|por|compra|cancel(?:ar|a|e)|devolver|reembols\w+)\b", re.I
)
SEM_IDIOMA = "o idioma da mensagem, que não ficou claro"
SEM_NOME = "o nome do cliente"
SEM_FALA = "a mensagem do cliente veio sem texto"
SEM_RESPOSTA = "o modelo do redator não respondeu"


def idioma_de(texto: str) -> Literal["en", "pt", "es"] | None:
    limpo = sem_identificadores(limpar(texto))
    ingles = contar_marcas(NAO.sub(" ", limpo))["EN-US"]
    portugues, espanhol, dos_dois = (len(m.findall(limpo)) for m in (PORTUGUES, ESPANHOL, DOS_DOIS))
    if espanhol > max(ingles, portugues):
        return "es"
    if portugues > max(ingles, espanhol):
        return "pt"
    return None if max(portugues, espanhol) + dos_dois > ingles else "en"


def nome_de(contato: str | None) -> str | None:
    nome = " ".join((contato or "").split())
    return nome if NOME.search(nome) and "@" not in nome else None


def nome_escrito(escrito: str) -> str | None:
    achados = [nome for nome in APRESENTACAO.findall(escrito) if nome not in NAO_E_NOME]
    return nome_de(achados[-1]) if achados else None


def encurtar(texto: str) -> str:
    if len(texto) <= COMECO_DA_MENSAGEM + FIM_DA_MENSAGEM:
        return texto
    comeco = texto[: COMECO_DA_MENSAGEM + 1].rsplit(maxsplit=1)[0][:COMECO_DA_MENSAGEM]
    fim = texto[-FIM_DA_MENSAGEM - 1 :].split(maxsplit=1)[-1][-FIM_DA_MENSAGEM:]
    return f"{comeco} {TRECHO_CORTADO} {fim}"


def o_que_o_cliente_escreveu(pedido: PedidoDeTexto, autor: str = "cliente") -> str:
    falas = (f.texto for f in pedido.entrada.falas if f.autor == autor)
    textos = [encurtar(texto) for texto in map(estado.limpar, falas) if texto]
    escrito = "\n\n".join(textos)
    while len(textos) > 1 and len(escrito) > MAX_DO_CLIENTE:
        textos.pop(0)
        escrito = "\n\n".join([ANTIGAS_CORTADAS, *textos])
    return escrito


def objetivo_de(pedido: PedidoDeTexto, catalogo: Catalogo) -> str:
    lida = pedido.classificacao
    codigo = lida.motivo or lida.provavel
    motivo = next((m for m in catalogo.motivos if m.codigo == codigo), None)
    if motivo is None:
        return "Responder à última mensagem do cliente."
    sub = next((s.nome for s in motivo.submotivos if s.codigo == lida.submotivo), None)
    assunto = f"{motivo.nome}, {sub}" if sub else motivo.nome
    return f"Responder à última mensagem do cliente, sobre: {assunto}."


def pedido_do_briefing(pedido: PedidoDeTexto, achado: PedidoEncontrado) -> PedidoDoBriefing:
    ficha = pedido.pedido.ficha
    if ficha and (ficha.plataforma, ficha.codigo) != (achado.plataforma, achado.codigo):
        ficha = None
    rastreios = pedido.pedido.rastreios if len(pedido.pedido.pedidos) == 1 else []
    comprado = achado.comprado_em
    return PedidoDoBriefing(
        codigo=achado.codigo,
        produto=achado.produto,
        valor_sem_taxas_usd=(
            ficha.valor_sem_taxas_usd if ficha and not ficha.base_incompleta else None
        ),
        valor_cobrado_usd=ficha.valor_cobrado_usd if ficha else None,
        comprado_em=comprado.astimezone(NOVA_YORK).date() if comprado else None,
        plataforma=achado.plataforma,
        rastreio=rastreios[0].codigo_rastreio if rastreios else None,
    )


def montar_briefing(pedido: PedidoDeTexto, catalogo: Catalogo) -> Briefing | str:
    entrada, escrito = pedido.entrada, o_que_o_cliente_escreveu(pedido)
    nome = nome_de(entrada.nome) or nome_escrito(escrito)
    if nome is None:
        return SEM_NOME
    if not estado.limpar(entrada.mensagem.texto) or not escrito:
        return SEM_FALA
    idioma = idioma_de(escrito)
    if idioma is None:
        return SEM_IDIOMA
    citados = codigos_citados(entrada.falas)
    incerto = pedido_incerto(pedido.pedido, citados)
    certos = [] if incerto else pedido.pedido.pedidos
    dos_certos = citados & codigos_de(certos)
    produtos = {p.produto for p in certos if p.produto}
    oferta = pedido.oferta if certos and not oferta_de_uma_pessoa(pedido.oferta) else None
    return Briefing(
        cliente=nome,
        objetivo=objetivo_de(pedido, catalogo),
        mensagens_do_cliente=escrito,
        respostas_da_equipe=o_que_o_cliente_escreveu(pedido, "agente") or None,
        primeiro_contato=(
            entrada.leitura_completa and not any(fala.autor == "agente" for fala in entrada.falas)
        ),
        assinatura=ASSINATURA,
        idioma=idioma,
        canal=entrada.canal,
        produto=produtos.pop() if len(produtos) == 1 else entrada.produto,
        pedidos=tuple(pedido_do_briefing(pedido, achado) for achado in certos),
        pedido_a_cancelar=min(dos_certos) if len(dos_certos) == 1 else None,
        pedido_localizado=bool(certos),
        oferta=oferta,
        nao_dizer=NAO_PROCURADO if incerto else None,
    )


def no_prazo[T](usar: Callable[[], T], segundos: float) -> T:
    fio = ThreadPoolExecutor(1)
    try:
        return fio.submit(usar).result(segundos)
    finally:
        fio.shutdown(wait=False)


def padroes_com(trechos: list[TrechoConhecimento], canal: Canal, secoes: Sequence[Secao]) -> str:
    pedidos = [*ESSENCIAIS, *(["SMS"] if canal == Canal.SMS else [])]
    essenciais = [secao.texto for pedido in pedidos if (secao := achar(pedido, secoes))]
    return "\n\n".join(dict.fromkeys([*essenciais, *(t.texto for t in trechos)]))


def sem_dado(falta: str) -> Rascunho:
    return Rascunho(sem_texto="falta_dado", falta=falta)


def sem_resposta(pedido: PedidoDeTexto, falha: ErroModelo) -> Rascunho:
    if pedido.entrada.tentativa < MAX_TENTATIVAS:
        raise falha
    logger.warning("Redator sem resposta (%s)", type(falha).__name__)
    return sem_dado(SEM_RESPOSTA)


def em_rascunho(redacao: Redacao, briefing: Briefing, padroes: str) -> Rascunho:
    aviso = redacao.aviso
    if redacao.falta:
        return sem_dado(" ".join(filter(None, (redacao.falta, aviso))))
    if redacao.texto_cliente:
        conhecidos = valores_do_caso(briefing, padroes).conhecidos
        return Rascunho(texto=redacao.texto_cliente, valores_conhecidos=conhecidos, falta=aviso)
    problemas = [p.detalhe for p in redacao.problemas]
    return Rascunho(sem_texto="reprovado", problemas=problemas, falta=aviso)


@dataclass(frozen=True)
class Redator:
    engine: Engine
    catalogo: Catalogo
    chave: str | None = field(repr=False)
    cliente: httpx.Client | None = None
    ficha: Callable[[str], str] | None = field(default=None, repr=False)

    def com_ficha(self, briefing: Briefing) -> Briefing:
        buscar, produto = self.ficha, briefing.produto
        if buscar is None or produto is None:
            return briefing
        try:
            texto = no_prazo(lambda: buscar(produto), PRAZO_DA_FICHA)
        except Exception as falha:
            logger.warning("Ficha do produto fora (%s)", type(falha).__name__)
            return briefing
        return briefing.model_copy(update={"ficha_do_produto": cortar(texto) or None})

    def __call__(self, pedido: PedidoDeTexto, medicao: Medicao) -> Rascunho:
        briefing = montar_briefing(pedido, self.catalogo)
        if isinstance(briefing, str):
            return sem_dado(briefing)
        try:
            escrever = self.escrever(medicao)
        except RedatorIndisponivel as falha:
            logger.warning("Redator fora: %s", falha)
            return sem_dado(str(falha))
        briefing = self.com_ficha(briefing)
        padroes = padroes_com(pedido.trechos, briefing.canal, secoes_atuais(self.engine))
        try:
            redacao = redigir(briefing, escrever, padroes)
        except ErroModelo as falha:
            return sem_resposta(pedido, falha)
        if redacao.falha:
            return sem_resposta(pedido, redacao.falha)
        return em_rascunho(redacao, briefing, padroes)

    def sem_tempo(self, pedido: PedidoDeTexto, _: Medicao) -> Rascunho:
        return sem_resposta(pedido, ErroTempo("o redator passou do prazo"))

    def escrever(self, medicao: Medicao) -> Escrever:
        configuracao = ler_configuracao_do_redator(self.engine)
        chamar = escrever_com(configuracao, chave=self.chave, cliente=self.cliente)

        def escrever(mensagens: list[dict[str, str]]) -> TextoDoModelo:
            return contar(
                medicao,
                configuracao.modelo,
                lambda: chamar(mensagens),
                lambda lida: (lida.uso.custo_usd, lida.uso.modelo or configuracao.modelo),
            )

        return escrever
