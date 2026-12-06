from dataclasses import dataclass

from sqlalchemy import Engine

from athena.conhecimento.regras import secoes_atuais
from athena.ferramentas.conhecimento import buscar_conhecimento
from athena.ferramentas.contratos import EntradaConhecimento, SaidaConhecimento


@dataclass(frozen=True)
class Consultor:
    engine: Engine

    def __call__(self, entrada: EntradaConhecimento) -> SaidaConhecimento:
        return buscar_conhecimento(entrada, secoes_atuais(self.engine))
