"""Persistência e fronteiras transacionais da ingestão no PostgreSQL."""

import json
import logging
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from typing import TYPE_CHECKING

from .dominio import (
    ANO,
    Categoria,
    Checkpoint,
    Conjunto,
    Contagem,
    Deputado,
    Despesa,
    FalhaPublicacao,
    Periodo,
    Retomada,
    Status,
    Votacao,
    Voto,
)

if TYPE_CHECKING:
    from psycopg import Connection


logger = logging.getLogger(__name__)


class Postgres:
    def __init__(self, conexao: "Connection") -> None:
        if not conexao.autocommit:
            raise ValueError("A conexão deve usar autocommit para confirmar cada lote separadamente.")
        self._conexao = conexao

    def preparar_sessao(self) -> None:
        self._conexao.execute("SET search_path TO pg_catalog, camara_em_dados, pg_temp")
        # Mantém o identificador do script anterior; versões diferentes também se excluem.
        linha = self._conexao.execute(
            "SELECT pg_try_advisory_lock(18662657, %s)", (ANO,)
        ).fetchone()
        if linha is None or not linha[0]:
            raise ValueError("Já existe uma carga deste projeto em execução no banco.")

    def iniciar(self, conjunto: Conjunto, origem: str, periodo: Periodo | None = None) -> int:
        linha = self._conexao.execute(
            """INSERT INTO execucao_carga (conjunto, origem, periodo_inicio, periodo_fim)
               VALUES (%s, %s, %s, %s) RETURNING id_execucao""",
            (conjunto, origem, periodo.inicio if periodo else None, periodo.fim if periodo else None),
        ).fetchone()
        if linha is None:
            raise FalhaPublicacao(f"Registro da execução de {conjunto} não retornou o ID.")
        logger.info("%s: execução %s", conjunto, linha[0])
        return linha[0]

    def progresso(self, codigo: int, contagem: Contagem, detalhe: dict,
                  status: Status = "em_andamento") -> None:
        self._conexao.execute(
            """UPDATE execucao_carga
               SET status = %s, quantidade_processada = %s, quantidade_rejeitada = %s,
                   detalhe_resultado = %s,
                   fim_em = CASE WHEN %s = 'em_andamento' THEN NULL ELSE clock_timestamp() END
               WHERE id_execucao = %s""",
            (status, contagem.processadas, contagem.rejeitadas,
             json.dumps(detalhe, ensure_ascii=False), status, codigo),
        )
        if status != "em_andamento":
            logger.info("Execução %s: %s (%s examinadas, %s rejeitadas)",
                        codigo, status, contagem.processadas, contagem.rejeitadas)

    def gravar_deputados(self, codigo: int, contagem: Contagem, registros: Iterable[Deputado]) -> None:
        self._gravar_cadastro("""
            INSERT INTO deputado (id_deputado, nome, sigla_partido, sigla_uf, id_execucao)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (id_deputado) DO UPDATE SET
                nome = EXCLUDED.nome, sigla_partido = EXCLUDED.sigla_partido,
                sigla_uf = EXCLUDED.sigla_uf, id_execucao = EXCLUDED.id_execucao
            """, codigo, contagem, registros)

    def gravar_categorias(self, codigo: int, contagem: Contagem, registros: Iterable[Categoria]) -> None:
        self._gravar_cadastro("""
            INSERT INTO categoria_despesa (id_categoria, descricao, id_execucao)
            VALUES (%s, %s, %s)
            ON CONFLICT (id_categoria) DO UPDATE SET
                descricao = EXCLUDED.descricao, id_execucao = EXCLUDED.id_execucao
            """, codigo, contagem, registros)

    def _gravar_cadastro(self, sql: str, codigo: int, contagem: Contagem,
                        registros: Iterable[Deputado | Categoria]) -> None:
        with self._publicacao():
            gravadas = self._gravar_linhas(sql, ((*linha, codigo) for linha in registros))
            self.progresso(codigo, contagem, {"gravadas": gravadas}, "concluida")

    def _gravar_linhas(self, sql: str, registros: Iterable[tuple]) -> int:
        with self._conexao.cursor() as cursor:
            cursor.executemany(sql, registros)
            return cursor.rowcount

    @contextmanager
    def _publicacao(self) -> Iterator[None]:
        from psycopg import Error

        try:
            with self._conexao.transaction():
                yield
        except Error as erro:
            raise FalhaPublicacao(str(erro)) from erro

    def registrar_cobertura(self, codigo: int, deputado: int, mes: int, status: Status,
                            contagem: Contagem, detalhe: str) -> None:
        publicacao = codigo if status == "concluida" else None
        self._conexao.execute(
            """INSERT INTO cobertura_despesa
                   (id_deputado, ano, mes, id_execucao, id_ultima_tentativa, status,
                    quantidade_processada, quantidade_rejeitada, detalhe_resultado)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (id_deputado, ano, mes) DO UPDATE SET
                   id_execucao = COALESCE(EXCLUDED.id_execucao, cobertura_despesa.id_execucao),
                   id_ultima_tentativa = EXCLUDED.id_ultima_tentativa, status = EXCLUDED.status,
                   quantidade_processada = EXCLUDED.quantidade_processada,
                   quantidade_rejeitada = EXCLUDED.quantidade_rejeitada,
                   detalhe_resultado = EXCLUDED.detalhe_resultado""",
            (deputado, ANO, mes, publicacao, codigo, status,
             contagem.processadas, contagem.rejeitadas, detalhe),
        )

    def publicar_despesas(self, codigo: int, deputado: int, mes: int, contagem: Contagem,
                          registros: list[Despesa], referencia: str) -> None:
        with self._publicacao():
            self.registrar_cobertura(codigo, deputado, mes, "concluida", contagem, referencia)
            self._conexao.execute(
                "DELETE FROM despesa WHERE id_deputado = %s AND ano = %s AND mes = %s",
                (deputado, ANO, mes),
            )
            gravadas = self._gravar_linhas("""
                INSERT INTO despesa (id_deputado, id_categoria, cod_documento,
                                     ano, mes, valor_documento, valor_liquido)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """, registros)
            if gravadas != contagem.processadas:
                raise ValueError("Contagem de despesas inseridas diverge da extração.")

    def publicar_votacao(self, codigo: int, votacao: Votacao, votos: Iterable[Voto],
                         contagem: Contagem, checkpoint: Checkpoint, referencia: str) -> None:
        with self._publicacao():
            self._conexao.execute(
                """INSERT INTO votacao (id_votacao, data, sigla_orgao, descricao, id_execucao)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (id_votacao) DO UPDATE SET
                       data = EXCLUDED.data, sigla_orgao = EXCLUDED.sigla_orgao,
                       descricao = EXCLUDED.descricao, id_execucao = EXCLUDED.id_execucao""",
                (*votacao, codigo),
            )
            self._gravar_linhas("""
                INSERT INTO voto (id_deputado, id_votacao, tipo_voto, data_registro_voto, id_execucao)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (id_deputado, id_votacao) DO UPDATE SET
                    tipo_voto = EXCLUDED.tipo_voto, data_registro_voto = EXCLUDED.data_registro_voto,
                    id_execucao = EXCLUDED.id_execucao
                """, ((*voto, codigo) for voto in votos))
            self.progresso(codigo, contagem, {"checkpoint": asdict(checkpoint), "referencia": referencia})

    def retomada(self, codigo: int, origem: str) -> Retomada:
        anterior = self._conexao.execute(
            """SELECT periodo_inicio, periodo_fim, quantidade_processada, quantidade_rejeitada,
                      detalhe_resultado
               FROM execucao_carga AS carga
               WHERE id_execucao = %s AND conjunto = 'votacoes_votos' AND origem = %s
                     AND status <> 'concluida'
                     AND NOT EXISTS (
                         SELECT 1 FROM votacao AS publicada
                         WHERE publicada.id_execucao > carga.id_execucao
                               AND publicada.data BETWEEN carga.periodo_inicio AND carga.periodo_fim
                     )""",
            (codigo, origem),
        ).fetchone()
        if anterior is None:
            raise ValueError("Execução de votações inexistente, concluída ou sucedida por carga sobreposta.")
        inicio, fim, processadas, rejeitadas, detalhe = anterior
        if inicio is None or fim is None:
            raise ValueError("Execução sem período de carga.")
        return Retomada(Periodo(inicio, fim), Contagem(processadas, rejeitadas), _checkpoint(detalhe))

    def checkpoint_confirmado(self, codigo: int) -> Checkpoint | None:
        linha = self._conexao.execute(
            "SELECT detalhe_resultado FROM execucao_carga WHERE id_execucao = %s", (codigo,)
        ).fetchone()
        if linha is None:
            raise ValueError(f"Execução de votações {codigo} não encontrada.")
        return _checkpoint(linha[0])


def _checkpoint(detalhe: str | None) -> Checkpoint | None:
    dados = json.loads(detalhe).get("checkpoint") if detalhe else None
    return Checkpoint(**dados) if dados else None
