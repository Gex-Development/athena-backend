from botocore.exceptions import ClientError

TEXTO = "frase-inventada-do-cliente"


def execucao(estado="SUCCEEDED", lidos=0, **extra):
    status = {"State": estado} | extra.pop("status", {})
    return {"Status": status, "Statistics": {"DataScannedInBytes": lidos}} | extra


def pagina(*linhas, proxima=None):
    celulas = [{"Data": [{} if v is None else {"VarCharValue": v} for v in li]} for li in linhas]
    colunas = {"ColumnInfo": [{"Name": "a"}, {"Name": "b"}]}
    conjunto = {"Rows": celulas, "ResultSetMetadata": colunas}
    return {"ResultSet": conjunto} | ({"NextToken": proxima} if proxima else {})


def erro_aws(codigo, status=400):
    resposta = {"Error": {"Code": codigo, "Message": TEXTO}}
    return ClientError(resposta | {"ResponseMetadata": {"HTTPStatusCode": status}}, "Operacao")


class AthenaFalso:
    def __init__(self, *estados, paginas=()):
        self.estados = list(estados) or [execucao()]
        self.paginas = list(paginas) or [pagina(("a", "b"), ("1", None))]
        self.pedidos, self.parou, self.esperas = [], [], []

    def proximo(self, fila):
        item = fila.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def start_query_execution(self, **pedido):
        self.pedidos.append(pedido)
        return {"QueryExecutionId": "1"}

    def get_query_execution(self, **_):
        return {"QueryExecution": self.proximo(self.estados)}

    def get_query_results(self, **pedido):
        self.pedidos.append(pedido)
        return self.proximo(self.paginas)

    def stop_query_execution(self, **pedido):
        self.parou.append(pedido["QueryExecutionId"])
        raise KeyError("sem resposta")
