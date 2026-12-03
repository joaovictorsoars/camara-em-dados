import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ingestao.src.cli import main
from ingestao.src.configuracao import Configuracao, carregar_configuracao


class ConfiguracaoTest(unittest.TestCase):
    def test_le_dsn_do_arquivo_sem_interpolar_percentual(self):
        dsn = "postgresql://camara:teste%40local@localhost/camara_em_dados"
        with TemporaryDirectory() as pasta, patch.dict("os.environ", {"DATABASE_URL": ""}):
            arquivo = Path(pasta) / "ingestao.conf"
            arquivo.write_text(f"[postgresql]\ndatabase_url = {dsn}\n", encoding="utf-8")
            self.assertEqual(carregar_configuracao(arquivo).dsn, dsn)

    def test_database_url_tem_prioridade_e_preserva_periodo_do_arquivo(self):
        with TemporaryDirectory() as pasta, patch.dict("os.environ", {"DATABASE_URL": "dbname=externo"}):
            arquivo = Path(pasta) / "ingestao.conf"
            arquivo.write_text(
                "[postgresql]\ndatabase_url = dbname=local\n[periodo]\ninicio = 2026-02\nfim = 2026-03\n",
                encoding="utf-8",
            )
            configuracao = carregar_configuracao(arquivo)
            self.assertEqual(configuracao.dsn, "dbname=externo")
            self.assertEqual((configuracao.inicio, configuracao.fim), ("2026-02", "2026-03"))

    def test_aceita_database_url_sem_arquivo(self):
        dsn = "postgresql://localhost/banco_alternativo"
        with TemporaryDirectory() as pasta, patch.dict("os.environ", {"DATABASE_URL": dsn}):
            configuracao = carregar_configuracao(Path(pasta) / "ausente.conf")
            self.assertEqual(configuracao.dsn, dsn)
            self.assertEqual((configuracao.inicio, configuracao.fim), (None, None))

    def test_rejeita_configuracao_sem_url(self):
        with TemporaryDirectory() as pasta, patch.dict("os.environ", {"DATABASE_URL": ""}):
            arquivo = Path(pasta) / "ingestao.conf"
            arquivo.write_text("[postgresql]\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "database_url"):
                carregar_configuracao(arquivo)

    def test_cli_valida_periodo_do_arquivo_antes_de_conectar(self):
        stderr = StringIO()
        with (
            patch("ingestao.src.cli.carregar_configuracao", return_value=Configuracao("dbname=local", "2025-01")),
            redirect_stderr(stderr),
            self.assertRaises(SystemExit) as erro,
        ):
            main([])
        self.assertEqual(erro.exception.code, 2)
        self.assertIn("formato AAAA-MM", stderr.getvalue())
