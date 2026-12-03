import os
import unittest
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from ingestao.src.aplicacao import Carga
from ingestao.src.camara import Camara, endereco
from ingestao.src.dominio import Periodo, periodo
from ingestao.src.postgres import Postgres


class ApiTest(unittest.TestCase):
    def test_periodo_e_janelas(self):
        with self.assertRaises(ValueError):
            periodo("2025-12", "2026-01", date(2026, 2, 5))
        with self.assertRaises(ValueError):
            periodo(None, "2026-03", date(2026, 2, 5))
        intervalo = periodo(None, None, date(2026, 4, 5))
        self.assertEqual(list(intervalo.janelas()), [
            Periodo(date(2026, 1, 1), date(2026, 3, 31)),
            Periodo(date(2026, 4, 1), date(2026, 4, 5)),
        ])

    def test_paginacao_e_ciclo(self):
        url = endereco("/exemplo", pagina=1)
        proxima = {"rel": "next", "href": "?pagina=2"}
        primeira = {"dados": [{"id": 1}], "links": [proxima]}
        ultima = {"dados": [{"id": 2}], "links": []}
        with patch("ingestao.src.camara.obter", side_effect=[primeira, ultima]):
            self.assertEqual(list(Camara().linhas(url)), [{"id": 1}, {"id": 2}])
        with (
            patch("ingestao.src.camara.obter", side_effect=[primeira, primeira]),
            self.assertRaisesRegex(ValueError, "Paginação"),
        ):
            list(Camara().linhas(url))

    def test_rejeita_pagina_truncada_ou_repetida(self):
        url = endereco("/exemplo", itens=2, pagina=1)
        pagina_2 = url.replace("pagina=1", "pagina=2")
        dados = [{"id": 1}, {"id": 2}]
        primeira = {"dados": dados, "links": [
            {"rel": "self", "href": url}, {"rel": "next", "href": pagina_2},
            {"rel": "last", "href": pagina_2},
        ]}
        for respostas in (
            [{"dados": dados, "links": [{"rel": "self", "href": url}]}],
            [primeira, {"dados": dados, "links": [
                {"rel": "self", "href": url}, {"rel": "last", "href": pagina_2},
            ]}],
        ):
            with (
                self.subTest(respostas=respostas),
                patch("ingestao.src.camara.obter", side_effect=respostas),
                self.assertRaisesRegex(ValueError, "Paginação"),
            ):
                list(Camara().linhas(url))


@unittest.skipUnless(os.getenv("INGESTAO_TEST_DSN"), "requer banco descartável vazio")
class CargaTest(unittest.TestCase):
    def test_postgres_exige_autocommit(self):
        import psycopg

        with (
            psycopg.connect(os.environ["INGESTAO_TEST_DSN"]) as banco,
            self.assertRaisesRegex(ValueError, "autocommit"),
        ):
            Postgres(banco)

    def test_publicacao_e_retomada(self):
        import psycopg

        intervalo = Periodo(date(2026, 1, 1), date(2026, 1, 31))
        despesa = {
            "ano": 2026, "mes": 1, "tipoDespesa": "Categoria",
            "codDocumento": "0", "valorDocumento": 1,
            "valorLiquido": Decimal("-0.123456789"),
        }
        votacao = {"id": "a", "data": "2026-01-05", "siglaOrgao": "PLEN"}
        voto = {"deputado_": {"id": 209787}, "tipoVoto": "Sim",
                "dataRegistroVoto": "2026-01-05T12:30:00"}
        despesas = [despesa, despesa]
        votos = {"a": [voto], "b": [dict(voto, dataRegistroVoto="2026-01-05T12:30:00Z")]}
        chamadas = []
        interromper_despesas = False

        def fonte(url):
            caminho = url.split("/api/v2/")[1].split("?")[0]
            if caminho == "referencias/deputados/tipoDespesa":
                dados = [{"cod": "1", "nome": "Categoria"}]
            elif caminho.endswith("/despesas"):
                dados = despesas
                if interromper_despesas:
                    if "pagina=2" in url:
                        raise ValueError("HTTP 504")
                    pagina_2 = url.replace("pagina=1", "pagina=2")
                    return {
                        "dados": [dict(despesa, valorLiquido=0)] * 100,
                        "links": [{"rel": "self", "href": url}, {"rel": "next", "href": pagina_2},
                                  {"rel": "last", "href": pagina_2}],
                    }
            elif caminho.startswith("deputados/"):
                codigo = int(caminho.split("/")[1])
                dados = {"id": codigo, "ultimoStatus": {"id": codigo, "nome": "Deputado"}}
            elif caminho == "votacoes":
                dados = [votacao, dict(votacao, id="b")]
            else:
                codigo = caminho.split("/")[1]
                chamadas.append(codigo)
                dados = votos[codigo]
            links = [{"rel": "self", "href": url}]
            if dados and "pagina=1" in url:
                links.append({"rel": "last", "href": url})
            return {"dados": dados, "links": links}

        with psycopg.connect(os.environ["INGESTAO_TEST_DSN"], autocommit=True) as banco:
            ddl = Path(__file__).resolve().parents[2] / "sql" / "ddl.sql"
            banco.execute(ddl.read_text(encoding="utf-8"))
            repositorio = Postgres(banco)
            repositorio.preparar_sessao()
            with psycopg.connect(os.environ["INGESTAO_TEST_DSN"], autocommit=True) as concorrente:
                with self.assertRaisesRegex(ValueError, "Já existe uma carga"):
                    Postgres(concorrente).preparar_sessao()
            carga = Carga(Camara(), repositorio)
            with patch("ingestao.src.camara.obter", side_effect=fonte), self.assertLogs(level="WARNING"):
                self.assertFalse(carga.executar(intervalo))
                self.assertEqual(banco.execute("SELECT count(*) FROM deputado").fetchone(), (10,))
                self.assertEqual(banco.execute(
                    "SELECT count(*), sum(valor_liquido) FROM despesa"
                ).fetchone(), (20, Decimal("-2.469135780")))
                self.assertEqual(banco.execute("SELECT count(*) FROM votacao").fetchone(), (1,))
                exec_votos = banco.execute(
                    "SELECT id_execucao FROM execucao_carga WHERE conjunto = 'votacoes_votos'"
                ).fetchone()[0]
                assinatura_legada = sha256(
                    b'[["a", "2026-01-05", "PLEN", null], ["b", "2026-01-05", "PLEN", null]]'
                ).hexdigest()
                self.assertEqual(banco.execute(
                    """SELECT detalhe_resultado::jsonb #>> '{checkpoint,assinatura}'
                       FROM execucao_carga WHERE id_execucao = %s""",
                    (exec_votos,),
                ).fetchone(), (assinatura_legada,))
                self.assertEqual(chamadas, ["a", "b"])
                chamadas.clear()
                banco.execute("""
                    INSERT INTO execucao_carga (conjunto, origem, periodo_inicio, periodo_fim, status, fim_em)
                    SELECT conjunto, origem, periodo_inicio, periodo_fim, 'falha', CURRENT_TIMESTAMP
                    FROM execucao_carga WHERE id_execucao = %s
                    """, (exec_votos,))
                votos["b"] = []
                self.assertTrue(carga.retomar_votacoes(exec_votos, intervalo.fim))
                self.assertEqual(chamadas, ["b"])

                with patch.object(Camara, "despesas", side_effect=ValueError("Fonte indisponível")):
                    self.assertFalse(carga.executar(intervalo))
                self.assertEqual(banco.execute(
                    """SELECT status FROM execucao_carga WHERE conjunto = 'despesas'
                       ORDER BY id_execucao DESC LIMIT 1"""
                ).fetchone(), ("falha",))
                self.assertEqual(banco.execute(
                    """SELECT conjunto FROM execucao_carga ORDER BY id_execucao DESC LIMIT 1"""
                ).fetchone(), ("votacoes_votos",))
                self.assertEqual(banco.execute("SELECT count(*) FROM voto").fetchone(), (1,))
                votos["b"] = [voto, dict(voto, tipoVoto="Não")]
                self.assertFalse(carga.executar(intervalo))
                self.assertEqual(banco.execute("SELECT count(*) FROM voto").fetchone(), (1,))
                antigo = banco.execute(
                    "SELECT id_execucao FROM cobertura_despesa WHERE id_deputado = 209787"
                ).fetchone()[0]
                votos["b"] = []
                banco.execute("ALTER TABLE despesa ADD CHECK (valor_liquido <> -999)")
                for resposta in ([], [dict(despesa, tipoDespesa="Incerta")],
                                 [dict(despesa, valorLiquido=Decimal("NaN"))],
                                 [dict(despesa, valorLiquido=-999)], None):
                    interromper_despesas = resposta is None
                    despesas[:] = resposta or []
                    votos["a"] = []
                    self.assertFalse(carga.executar(intervalo))
                    self.assertEqual(banco.execute("SELECT count(*) FROM despesa").fetchone(), (20,))
                    self.assertEqual(banco.execute("SELECT count(*) FROM voto").fetchone(), (1,))
                    self.assertEqual(banco.execute(
                        "SELECT id_execucao, id_ultima_tentativa <> id_execucao "
                        "FROM cobertura_despesa WHERE id_deputado = 209787"
                    ).fetchone(), (antigo, True))

                class InterrompeAposCommit:
                    def __getattr__(self, nome):
                        return getattr(banco, nome)

                    @contextmanager
                    def transaction(self):
                        with banco.transaction():
                            yield
                        raise KeyboardInterrupt

                carga_interrompida = Carga(Camara(), Postgres(InterrompeAposCommit()))
                self.assertFalse(carga_interrompida.importar_votacoes(intervalo))
                exec_votos = banco.execute(
                    "SELECT max(id_execucao) FROM execucao_carga WHERE conjunto = 'votacoes_votos'"
                ).fetchone()[0]
                chamadas.clear()
                self.assertTrue(carga.retomar_votacoes(exec_votos, intervalo.fim))
                self.assertEqual(chamadas, ["b"])
