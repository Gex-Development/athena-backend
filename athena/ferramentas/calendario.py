import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

NOVA_YORK = ZoneInfo("America/New_York")
DIAS_DA_SEMANA = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
SEGUNDA, QUINTA, SABADO, DOMINGO = 0, 3, 5, 6
MAIOR_INICIO = timedelta(days=731)
MAIOR_PRAZO = 60
FECHA_TUDO = "praticamente tudo: USPS, UPS, FedEx e as demais"
FECHA_SO_USPS = "só a USPS (UPS, FedEx e as demais funcionam)"


@dataclass(frozen=True)
class Feriado:
    data: date
    nome: str
    fecha_todas: bool


@dataclass(frozen=True)
class Transportadora:
    nome: str
    fecha_em: str
    so_grandes: bool

    def fecha(self, feriado: Feriado) -> bool:
        return feriado.fecha_todas or not self.so_grandes


def dia_fixo(ano: int, mes: int, dia: int) -> date:
    data = date(ano, mes, dia)
    ajuste = {SABADO: -1, DOMINGO: 1}.get(data.weekday(), 0)
    return data + timedelta(days=ajuste)


def dia_da_semana(ano: int, mes: int, semana: int, posicao: int) -> date:
    primeiro = date(ano, mes, 1)
    return primeiro + timedelta(days=(semana - primeiro.weekday()) % 7 + 7 * (posicao - 1))


def memorial_day(ano: int) -> date:
    ultimo = date(ano, 5, 31)
    return ultimo - timedelta(days=ultimo.weekday())


def feriados_do_ano(ano: int) -> list[Feriado]:
    luther_king = dia_da_semana(ano, 1, SEGUNDA, 3)
    return [
        Feriado(dia_fixo(ano, 1, 1), "Ano Novo (New Year's Day)", True),
        Feriado(luther_king, "Dia de Martin Luther King Jr.", False),
        Feriado(dia_da_semana(ano, 2, SEGUNDA, 3), "Dia dos Presidentes (Presidents' Day)", False),
        Feriado(memorial_day(ano), "Memorial Day", True),
        Feriado(dia_fixo(ano, 6, 19), "Juneteenth", False),
        Feriado(dia_fixo(ano, 7, 4), "Dia da Independência (4 de Julho)", True),
        Feriado(dia_da_semana(ano, 9, SEGUNDA, 1), "Labor Day (Dia do Trabalho)", True),
        Feriado(dia_da_semana(ano, 10, SEGUNDA, 2), "Columbus Day", False),
        Feriado(dia_fixo(ano, 11, 11), "Dia dos Veteranos (Veterans Day)", False),
        Feriado(dia_da_semana(ano, 11, QUINTA, 4), "Ação de Graças (Thanksgiving Day)", True),
        Feriado(dia_fixo(ano, 12, 25), "Natal (Christmas Day)", True),
    ]


def feriados_entre(inicio: date, fim: date) -> list[Feriado]:
    anos = range(inicio.year, fim.year + 2)
    achados = [f for ano in anos for f in feriados_do_ano(ano) if inicio <= f.data <= fim]
    return sorted(achados, key=lambda f: f.data)


def transportadora_de(nome: str | None) -> Transportadora:
    texto = (nome or "").strip()
    if re.search(r"\busps\b|postal service|correio dos eua", texto, re.IGNORECASE):
        return Transportadora("USPS", "todos os 11 feriados federais", False)
    if re.search(r"\bups\b|fedex|dhl|amazon", texto, re.IGNORECASE):
        return Transportadora(texto, "os 6 grandes feriados federais", True)
    rotulo = texto or "transportadora não informada"
    return Transportadora(rotulo, "os 6 grandes feriados federais (presumido)", True)


def dia_util(data: date, transportadora: Transportadora) -> bool:
    if data.weekday() >= SABADO:
        return False
    return not any(transportadora.fecha(f) for f in feriados_entre(data, data))


def somar_dias_uteis(inicio: date, quantos: int, transportadora: Transportadora) -> date:
    data = inicio
    while quantos:
        data += timedelta(days=1)
        quantos -= dia_util(data, transportadora)
    return data


def dias_uteis_entre(inicio: date, fim: date, transportadora: Transportadora) -> int:
    dias = (inicio + timedelta(days=n) for n in range(1, (fim - inicio).days + 1))
    return sum(dia_util(dia, transportadora) for dia in dias)


def hoje_nos_eua(agora: datetime | None = None) -> date:
    return (agora or datetime.now(UTC)).astimezone(NOVA_YORK).date()


def por_extenso(data: date) -> str:
    return f"{data:%d/%m/%Y} ({DIAS_DA_SEMANA[data.weekday()]})"


def descrever(feriado: Feriado) -> dict[str, str]:
    return {
        "data": f"{feriado.data:%d/%m/%Y}",
        "dia_semana": DIAS_DA_SEMANA[feriado.data.weekday()],
        "feriado": feriado.nome,
        "fecha": FECHA_TUDO if feriado.fecha_todas else FECHA_SO_USPS,
    }


def listar(inicio: date, fim: date) -> list[dict[str, str]]:
    return [descrever(feriado) for feriado in feriados_entre(inicio, fim)]


def ler_inicio(texto: str, hoje: date) -> date | Literal["invalida", "fora"]:
    try:
        inicio = datetime.strptime(texto, "%Y-%m-%d").date()
    except ValueError:
        return "invalida"
    return inicio if timedelta() <= hoje - inicio <= MAIOR_INICIO else "fora"


ERROS_DE_INICIO = {
    "invalida": "data_inicio inválida: use AAAA-MM-DD.",
    "fora": "data_inicio precisa estar entre 2 anos atrás e hoje.",
}


def calendario_eua(
    data_inicio: str | None = None,
    dias_uteis: int | None = None,
    transportadora: str | None = None,
    agora: datetime | None = None,
) -> dict[str, Any]:
    hoje = hoje_nos_eua(agora)
    regra = transportadora_de(transportadora)
    do_dia = listar(hoje, hoje)
    saida: dict[str, Any] = {
        "hoje_eua": por_extenso(hoje),
        "hoje_e_dia_util": dia_util(hoje, regra),
        "regra_da_transportadora": (
            f"{regra.nome}: fecha em {regra.fecha_em}; sábado e domingo não contam como dia útil"
        ),
        "feriado_hoje": do_dia[0] if do_dia else None,
        "feriados_proximos_15_dias": listar(hoje + timedelta(days=1), hoje + timedelta(days=15)),
    }
    if dias_uteis is not None and not (data_inicio and 1 <= dias_uteis <= MAIOR_PRAZO):
        return saida | {"erro": "dias_uteis vai de 1 a 60 e precisa de data_inicio."}
    if not data_inicio:
        saida["feriados_ultimos_10_dias"] = listar(
            hoje - timedelta(days=10), hoje - timedelta(days=1)
        )
        return saida
    inicio = ler_inicio(data_inicio, hoje)
    if isinstance(inicio, str):
        return saida | {"erro": ERROS_DE_INICIO[inicio]}
    saida |= {
        "inicio": f"{inicio:%d/%m/%Y}",
        "dias_corridos_desde_inicio": (hoje - inicio).days,
        "dias_uteis_desde_inicio": dias_uteis_entre(inicio, hoje, regra),
        "feriados_desde_inicio": listar(inicio + timedelta(days=1), hoje),
        "contagem_comeca_em": f"{somar_dias_uteis(inicio, 1, regra):%d/%m/%Y}",
    }
    if dias_uteis is not None:
        limite = somar_dias_uteis(inicio, dias_uteis, regra)
        no_prazo = feriados_entre(inicio + timedelta(days=1), limite)
        saida["prazo"] = {
            "dias_uteis": dias_uteis,
            "data_limite": por_extenso(limite),
            "ja_venceu": hoje > limite,
            "feriados_no_prazo": [descrever(f) for f in no_prazo if regra.fecha(f)],
        }
    return saida
