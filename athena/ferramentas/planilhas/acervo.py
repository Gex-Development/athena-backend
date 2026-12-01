from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

import httpx
from sqlalchemy import Engine

from athena.config.settings import Settings
from athena.ferramentas.externo import dobrar, inerte
from athena.ferramentas.registro import ErroEntrada
from athena.planilhas.acesso import ler_selecao, token_de_acesso
from athena.planilhas.drive import Arquivo, Drive
from athena.planilhas.google import ErroGoogle, get_http
from athena.planilhas.grade import Aba, Folha, Leitor

MAX_NOME = 80
MENOR_NOME_CONTIDO = 4
INDISPONIVEL = (
    "As planilhas não estão disponíveis agora (integração desconectada ou nenhuma planilha "
    "ligada). Avise o analista."
)

Saida = dict[str, Any]


class Lida(NamedTuple):
    nome: str
    abas: list[Aba]
    erro: str = ""


def texto(argumentos: Mapping[str, Any], campo: str) -> str:
    valor = argumentos.get(campo)
    return "" if valor is None else str(valor).strip()


def segura(usar: Callable[[Mapping[str, Any]], Saida]) -> Callable[[Mapping[str, Any]], Saida]:
    def executar(argumentos: Mapping[str, Any]) -> Saida:
        try:
            return inerte(usar(argumentos))
        except ErroGoogle as falha:
            raise ErroEntrada(falha.mensagem) from None
        except ErroEntrada as falha:
            raise ErroEntrada(inerte(str(falha))) from None

    return executar


def escolher_planilha(ligadas: Mapping[str, str], pedida: str) -> str:
    nomes = "; ".join(ligadas.values())
    if pedida in ligadas:
        return pedida
    if not pedida:
        if len(ligadas) == 1:
            return next(iter(ligadas))
        raise ErroEntrada(f'Informe "planilha". Planilhas ligadas: {nomes}.')
    procurada = dobrar(pedida)
    titulos = {id: dobrar(nome).strip() for id, nome in ligadas.items()}
    achadas = [id for id, titulo in titulos.items() if titulo == procurada] or [
        id
        for id, titulo in titulos.items()
        if procurada in titulo or (len(titulo) >= MENOR_NOME_CONTIDO and titulo in procurada)
    ]
    if len(achadas) == 1:
        return achadas[0]
    motivo = "Mais de uma planilha combina com" if achadas else "Não há planilha ligada chamada"
    raise ErroEntrada(f'{motivo} "{pedida[:MAX_NOME]}". Planilhas ligadas: {nomes}.')


def folhas_chamadas(folhas: Sequence[Folha], pedida: str) -> list[Folha]:
    procurada = dobrar(pedida)
    iguais = [folha for folha in folhas if dobrar(folha.titulo).strip() == procurada]
    return iguais or [folha for folha in folhas if procurada in dobrar(folha.titulo)]


def escolher_aba(folhas: Sequence[Folha], pedida: str) -> Folha:
    achadas = folhas_chamadas(folhas, pedida) if pedida else folhas
    if len(achadas) == 1:
        return achadas[0]
    motivo = "Mais de uma aba combina com" if achadas else "Não há aba chamada"
    inicio = f'{motivo} "{pedida[:MAX_NOME]}".' if pedida else 'Informe "aba".'
    titulos = "; ".join(folha.titulo for folha in folhas) or "nenhuma"
    raise ErroEntrada(f"{inicio} Abas da planilha: {titulos}.")


@dataclass(frozen=True)
class Acervo:
    settings: Settings = field(repr=False)
    engine: Engine
    http: httpx.Client

    def ligadas(self) -> dict[str, str]:
        ligadas = ler_selecao(self.engine)
        if not ligadas:
            raise ErroEntrada(INDISPONIVEL)
        return ligadas

    def leitor(self) -> Leitor:
        return Leitor(self.http, token_de_acesso(self.settings, self.engine, self.http))

    def no_drive(self, id: str) -> Arquivo:
        token = token_de_acesso(self.settings, self.engine, self.http)
        return Drive(self.http, token).abrir(id, ler_selecao(self.engine))

    def ler(self, planilha: str = "", aba: str = "") -> list[Lida]:
        ligadas = self.ligadas()
        ids = [escolher_planilha(ligadas, planilha)] if planilha else list(ligadas)
        leitor = self.leitor()
        lidas = [ler_uma(leitor, id, ligadas[id], aba) for id in ids]
        if all(lida.erro for lida in lidas):
            raise ErroEntrada(lidas[0].erro)
        return lidas

    def ler_aba(self, planilha: str, aba: str, de: int, ate: int) -> tuple[str, Aba]:
        ligadas = self.ligadas()
        id = escolher_planilha(ligadas, planilha)
        leitor = self.leitor()
        folha = escolher_aba(leitor.folhas(id), aba)
        if folha.limite < ate and de <= folha.linhas and folha.limite < folha.linhas:
            return ligadas[id], leitor.janela(id, folha, de)
        return ligadas[id], leitor.abas(id, [folha])[0]


def ler_uma(leitor: Leitor, id: str, nome: str, aba: str) -> Lida:
    try:
        folhas = leitor.folhas(id)
        return Lida(nome, leitor.abas(id, folhas_chamadas(folhas, aba) if aba else folhas))
    except ErroGoogle as falha:
        return Lida(nome, [], falha.mensagem)


def acervo_de(settings: Settings, engine: Engine, http: httpx.Client | None) -> Acervo | None:
    if not settings.planilhas_configuradas:
        return None
    return Acervo(settings, engine, http or get_http())
