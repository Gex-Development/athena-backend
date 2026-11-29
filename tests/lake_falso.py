from datetime import UTC, datetime, timedelta

from athena.identificacao.chaves import hash_do_email, hash_do_telefone
from athena.identificacao.pedidos import Grupo

T0 = datetime(2026, 10, 1, 12, tzinfo=UTC)


def grupo(id_grupo, email, dias_antes=6, telefone=None, clientes_no_telefone=1, codigos=None):
    return Grupo(
        gateway="buygoods",
        id_grupo=id_grupo,
        id_cliente=hash_do_email(email),
        comprado_em=T0 - timedelta(days=dias_antes),
        codigos=codigos or (id_grupo,),
        produto="produto-x",
        telefone=hash_do_telefone(telefone),
        clientes_no_telefone=clientes_no_telefone if telefone else None,
    )


class LakeFalso:
    def __init__(self, *grupos):
        self.grupos = grupos
        self.pedidos = []

    def buscar(self, chaves):
        self.pedidos.append(chaves)
        return [
            g
            for g in self.grupos
            if g.id_cliente in chaves.clientes
            or g.telefone in chaves.telefones
            or g.citaveis & chaves.codigos
        ]
