"""Configuração externa da ingestão."""

import os
from configparser import ConfigParser, Error
from dataclasses import dataclass, field
from pathlib import Path

ARQUIVO_CONFIGURACAO = Path(__file__).resolve().parents[1] / "ingestao.conf"


@dataclass(frozen=True)
class Configuracao:
    dsn: str = field(repr=False)
    inicio: str | None = None
    fim: str | None = None


def carregar_configuracao(arquivo: Path = ARQUIVO_CONFIGURACAO) -> Configuracao:
    dsn = os.getenv("DATABASE_URL", "").strip()
    configuracao = ConfigParser(interpolation=None)
    try:
        with arquivo.open(encoding="utf-8") as entrada:
            configuracao.read_file(entrada)
    except FileNotFoundError:
        if dsn:
            return Configuracao(dsn)
        raise ValueError(f"Arquivo {arquivo} não encontrado. Configure DATABASE_URL ou crie o arquivo.") from None
    except (OSError, UnicodeError, Error):
        raise ValueError(f"Não foi possível ler {arquivo} como configuração INI em UTF-8.") from None

    dsn = dsn or configuracao.get("postgresql", "database_url", fallback="").strip()
    if not dsn:
        raise ValueError(f"Defina database_url na seção [postgresql] de {arquivo} ou use DATABASE_URL.")
    return Configuracao(
        dsn=dsn,
        inicio=configuracao.get("periodo", "inicio", fallback="").strip() or None,
        fim=configuracao.get("periodo", "fim", fallback="").strip() or None,
    )
