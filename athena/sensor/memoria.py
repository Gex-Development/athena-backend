import hashlib
import json
import logging
from dataclasses import asdict, dataclass
from typing import Any

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from athena.sensor.jev import MODELO
from athena.sensor.marcas import Marca, PerguntaJev

logger = logging.getLogger("athena.sensor")

LER = text("SELECT marca FROM athena.leituras_do_sensor WHERE chave = :chave")
APAGAR = text(
    "DELETE FROM athena.leituras_do_sensor WHERE chave = :chave AND marca = CAST(:marca AS jsonb)"
)
INCOMPATIVEL = (TypeError, ValueError)
GUARDAR = text(
    "INSERT INTO athena.leituras_do_sensor (chave, marca) VALUES (:chave, CAST(:marca AS jsonb)) "
    "ON CONFLICT (chave) DO NOTHING"
)


def chave_da(versao: str, codigo: str, pergunta: PerguntaJev, estado: dict[str, Any]) -> str:
    entrada = [versao, MODELO, codigo, asdict(pergunta), estado]
    texto = json.dumps(entrada, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(texto.encode("utf-8", "surrogatepass")).hexdigest()


@dataclass(frozen=True)
class Memoria:
    engine: Engine

    def lembrar(self, chave: str) -> Marca | None:
        try:
            with self.engine.connect() as conexao:
                guardada = conexao.execute(LER, {"chave": chave}).scalar()
        except SQLAlchemyError as falha:
            logger.warning("Leitura guardada do sensor fora (%s)", type(falha).__name__)
            return None
        try:
            return Marca(**guardada) if guardada else None
        except INCOMPATIVEL:
            self.apagar(chave, guardada)
            return None

    def apagar(self, chave: str, incompativel: dict[str, Any]) -> None:
        try:
            with self.engine.begin() as conexao:
                conexao.execute(APAGAR, {"chave": chave, "marca": json.dumps(incompativel)})
        except SQLAlchemyError as falha:
            logger.warning(
                "Leitura incompatível do sensor não foi apagada (%s)", type(falha).__name__
            )

    def guardar(self, chave: str, marca: Marca) -> Marca:
        try:
            with self.engine.begin() as conexao:
                conexao.execute(GUARDAR, {"chave": chave, "marca": json.dumps(asdict(marca))})
        except SQLAlchemyError as falha:
            logger.warning("Leitura do sensor não foi guardada (%s)", type(falha).__name__)
            return marca
        return self.lembrar(chave) or marca
