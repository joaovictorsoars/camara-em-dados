"""Regras e registros da ingestão, independentes de HTTP e PostgreSQL."""

import re
from calendar import monthrange
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Generic, Literal, NamedTuple, TypeVar

ANO = 2026
DEPUTADOS = (209787, 204379, 220714, 74060, 74160, 141533, 204455, 204482, 220632, 220674)
Status = Literal["em_andamento", "concluida", "parcial", "falha"]
Conjunto = Literal["deputados", "categorias", "despesas", "votacoes_votos"]


class FalhaPublicacao(RuntimeError):
    """O repositório não confirmou a publicação."""


@dataclass(frozen=True)
class Periodo:
    inicio: date
    fim: date

    def __post_init__(self) -> None:
        if not date(ANO, 1, 1) <= self.inicio <= self.fim <= date(ANO, 12, 31):
            raise ValueError(f"Intervalo fora do recorte de {ANO} ou invertido.")

    def janelas(self) -> Iterator["Periodo"]:
        inicio = self.inicio
        while inicio <= self.fim:
            mes = min(inicio.month + 2, 12)
            fim = min(self.fim, date(ANO, mes, monthrange(ANO, mes)[1]))
            yield Periodo(inicio, fim)
            inicio = fim + timedelta(days=1)


def periodo(inicio: str | None, fim: str | None, hoje: date) -> Periodo:
    limite = min(hoje, date(ANO, 12, 31))

    def mes(valor: str | None, padrao: int) -> int:
        if valor is None:
            return padrao
        if not re.fullmatch(rf"{ANO}-(0[1-9]|1[0-2])", valor):
            raise ValueError(f"Informe uma competência de {ANO} no formato AAAA-MM.")
        return int(valor[-2:])

    primeiro = date(ANO, mes(inicio, 1), 1)
    ultimo_mes = mes(fim, limite.month)
    if primeiro > limite or date(ANO, ultimo_mes, 1) > limite:
        raise ValueError("Intervalo posterior à data atual.")
    return Periodo(primeiro, min(limite, date(ANO, ultimo_mes, monthrange(ANO, ultimo_mes)[1])))


class Deputado(NamedTuple):
    codigo: int
    nome: str
    partido: str | None
    uf: str | None


class Categoria(NamedTuple):
    codigo: str
    nome: str


class Despesa(NamedTuple):
    deputado: int
    categoria: str
    documento: str | None
    ano: int
    mes: int
    valor_documento: Decimal
    valor_liquido: Decimal


class Votacao(NamedTuple):
    codigo: str
    data: date
    orgao: str
    descricao: str | None


class Voto(NamedTuple):
    deputado: int
    votacao: str
    tipo: str
    horario: datetime | None


@dataclass
class Contagem:
    processadas: int = 0
    rejeitadas: int = 0


@dataclass(frozen=True)
class Rejeicao:
    motivo: str


Registro_co = TypeVar("Registro_co", covariant=True)


@dataclass(frozen=True)
class Coleta(Generic[Registro_co]):
    referencia: str
    linhas: Iterable[Registro_co | Rejeicao]


@dataclass(frozen=True)
class Checkpoint:
    """Campos compatíveis com o JSON gravado pelo script original."""

    janela: str
    assinatura: str
    posicao: int
    ultima_votacao: str
    publicados: int
    votos_vazios: int


@dataclass(frozen=True)
class Retomada:
    periodo: Periodo
    contagem: Contagem
    checkpoint: Checkpoint | None
