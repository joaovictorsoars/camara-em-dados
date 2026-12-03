"""Interface de linha de comando para a carga."""

import argparse
import logging
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from .aplicacao import Carga
from .camara import Camara
from .configuracao import carregar_configuracao
from .dominio import FalhaPublicacao, periodo
from .postgres import Postgres

logger = logging.getLogger(__name__)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ingestao.src",
        description="Importa dados públicos da Câmara dos Deputados para o PostgreSQL.",
        epilog="Lê ingestao/ingestao.conf, com prioridade para DATABASE_URL. Requer sql/ddl.sql já aplicado.",
    )
    parser.add_argument("--inicio", metavar="AAAA-MM", help="sobrescreve o início definido em [periodo]")
    parser.add_argument("--fim", metavar="AAAA-MM", help="sobrescreve o fim definido em [periodo]")
    parser.add_argument("--retomar", type=int, metavar="ID", help="retoma a execução de votações indicada")
    args = parser.parse_args(argv)
    hoje = datetime.now(timezone(timedelta(hours=-3))).date()  # Brasília em 2026

    if args.retomar is not None and (
        args.retomar <= 0 or args.inicio is not None or args.fim is not None
    ):
        parser.error("--retomar exige um ID positivo e não aceita --inicio ou --fim.")

    try:
        configuracao = carregar_configuracao()
        if args.retomar is None:
            inicio = configuracao.inicio if args.inicio is None else args.inicio
            fim = configuracao.fim if args.fim is None else args.fim
            intervalo = periodo(inicio, fim, hoje)
    except ValueError as erro:
        parser.error(str(erro))
    try:
        import psycopg
    except ImportError:
        parser.error("Instale as dependências: python -m pip install -r ingestao/requirements.txt")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        # Autocommit evita deixar transações abertas durante a coleta; o adaptador
        # abre transações explícitas somente nas publicações.
        with psycopg.connect(configuracao.dsn, autocommit=True, connect_timeout=10) as conexao:
            repositorio = Postgres(conexao)
            repositorio.preparar_sessao()
            carga = Carga(Camara(), repositorio)
            if args.retomar is not None:
                ok = carga.retomar_votacoes(args.retomar, hoje)
            else:
                ok = carga.executar(intervalo)
    except (psycopg.Error, ValueError, FalhaPublicacao) as erro:
        logger.error("Ingestão: %s", erro)
        return 1
    except KeyboardInterrupt:
        logger.warning("Ingestão interrompida.")
        return 130
    return 0 if ok else 1
