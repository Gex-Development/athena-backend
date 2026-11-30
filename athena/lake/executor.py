import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

from athena.lake import esquema

PRAZO = 15.0
INTERVALO = 0.3
MAX_LINHAS = 3000
MAX_POR_PAGINA = 1000
MAX_PARAMETRO = 1024
FINAIS = {"SUCCEEDED", "FAILED", "CANCELLED"}
LEU_DEMAIS = "a consulta passou do teto de bytes"

Linha = dict[str, str | None]


class FalhaLake(Exception):
    pass


@dataclass(frozen=True)
class ResultadoLake:
    linhas: list[Linha] = field(repr=False)
    bytes_lidos: int | None = None


def literal(valor: str) -> str:
    texto = "'" + valor.replace("'", "''") + "'"
    if "\0" in texto or len(texto) > MAX_PARAMETRO:
        raise FalhaLake("um parâmetro da consulta não é aceito")
    return texto


class ExecutorAthena:
    def __init__(
        self,
        cliente: Any,
        workgroup: str,
        teto_bytes: int,
        saida: str | None = None,
        relogio: Callable[[], float] = time.monotonic,
        esperar: Callable[[float], None] = time.sleep,
    ) -> None:
        self.cliente, self.workgroup, self.teto_bytes = cliente, workgroup, teto_bytes
        self.saida, self.relogio, self.esperar = saida, relogio, esperar

    def executar(
        self,
        sql: str,
        parametros: Sequence[str],
        max_linhas: int = MAX_LINHAS,
        prazo: float = PRAZO,
    ) -> ResultadoLake:
        limite = self.relogio() + prazo
        consulta = self.comecar(sql, parametros)
        execucao = self.aguardar(consulta, limite)
        self.conferir(execucao)
        return ResultadoLake(self.ler(consulta, max_linhas, limite), bytes_lidos(execucao))

    def comecar(self, sql: str, parametros: Sequence[str]) -> str:
        opcoes: dict[str, Any] = {}
        if parametros:
            opcoes["ExecutionParameters"] = [literal(valor) for valor in parametros]
        if self.saida:
            opcoes["ResultConfiguration"] = {"OutputLocation": self.saida}
        return self.cliente.start_query_execution(
            QueryString=sql,
            WorkGroup=self.workgroup,
            QueryExecutionContext={"Catalog": "AwsDataCatalog", "Database": esquema.BANCO},
            **opcoes,
        )["QueryExecutionId"]

    def aguardar(self, consulta: str, limite: float) -> dict[str, Any]:
        try:
            while True:
                self.conferir_prazo(limite)
                resposta = self.cliente.get_query_execution(QueryExecutionId=consulta)
                execucao = resposta["QueryExecution"]
                if execucao["Status"]["State"] in FINAIS:
                    return execucao
                if self.passou_do_teto(execucao):
                    raise FalhaLake(LEU_DEMAIS)
                self.esperar(INTERVALO)
        except BaseException:
            self.cancelar(consulta)
            raise

    def conferir_prazo(self, limite: float) -> None:
        if not self.relogio() < limite:
            raise FalhaLake("a consulta passou do prazo")

    def cancelar(self, consulta: str) -> None:
        with suppress(Exception):
            self.cliente.stop_query_execution(QueryExecutionId=consulta)

    def passou_do_teto(self, execucao: dict[str, Any]) -> bool:
        return (bytes_lidos(execucao) or 0) > self.teto_bytes

    def conferir(self, execucao: dict[str, Any]) -> None:
        status = execucao["Status"]
        motivo = str(status.get("StateChangeReason", "")).lower()
        if self.passou_do_teto(execucao) or "bytes scanned limit" in motivo:
            raise FalhaLake(LEU_DEMAIS)
        if status["State"] != "SUCCEEDED":
            categoria = status.get("AthenaError", {}).get("ErrorCategory")
            do_lake = "recusou" if categoria == 2 else "não concluiu"
            raise FalhaLake(f"o lake {do_lake} a consulta")
        if execucao.get("SubstatementType", "SELECT") != "SELECT":
            raise FalhaLake("o lake não tratou a consulta como leitura")

    def ler(self, consulta: str, max_linhas: int, limite: float) -> list[Linha]:
        colunas: list[str] = []
        brutas: list[list[str | None]] = []
        proxima: dict[str, str] = {}
        while True:
            self.conferir_prazo(limite)
            pagina = self.cliente.get_query_results(
                QueryExecutionId=consulta, MaxResults=MAX_POR_PAGINA, **proxima
            )
            conjunto = pagina["ResultSet"]
            colunas = colunas or [c["Name"] for c in conjunto["ResultSetMetadata"]["ColumnInfo"]]
            brutas += [[c.get("VarCharValue") for c in linha["Data"]] for linha in conjunto["Rows"]]
            if len(brutas) > max_linhas + 1:
                raise FalhaLake("a consulta trouxe linhas demais")
            if not pagina.get("NextToken"):
                break
            proxima = {"NextToken": pagina["NextToken"]}
        if brutas[:1] != [colunas]:
            raise FalhaLake("o lake respondeu sem o cabeçalho")
        return [dict(zip(colunas, linha, strict=True)) for linha in brutas[1:]]


def bytes_lidos(execucao: dict[str, Any]) -> int | None:
    return execucao.get("Statistics", {}).get("DataScannedInBytes")
