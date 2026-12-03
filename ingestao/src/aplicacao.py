"""Coordenação das cargas, sem dependência do cliente HTTP ou do driver SQL."""

import hashlib
import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import asdict
from datetime import date
from typing import TypeVar

from .dominio import (
    ANO,
    DEPUTADOS,
    Categoria,
    Checkpoint,
    Coleta,
    Conjunto,
    Contagem,
    Deputado,
    Despesa,
    FalhaPublicacao,
    Periodo,
    Rejeicao,
    Retomada,
    Status,
    Votacao,
)
from .portas import Fonte, Repositorio

Cadastro = TypeVar("Cadastro", Deputado, Categoria)
Registro = TypeVar("Registro")
Chave = TypeVar("Chave", int, str)
logger = logging.getLogger(__name__)


class Carga:
    def __init__(self, fonte: Fonte, repositorio: Repositorio) -> None:
        self._fonte = fonte
        self._repositorio = repositorio

    def executar(self, periodo: Periodo) -> bool:
        deputados = self._importar_cadastro(
            "deputados", self._fonte.deputados, self._repositorio.gravar_deputados,
        )
        categorias = self._importar_cadastro(
            "categorias", self._fonte.categorias, self._repositorio.gravar_categorias,
        )
        if deputados is None:
            return False
        despesas_ok = categorias is not None and self._importar_despesas(
            periodo, {categoria.nome: categoria.codigo for categoria in categorias}
        )
        votacoes_ok = self.importar_votacoes(periodo)
        return despesas_ok and votacoes_ok

    def _importar_cadastro(
        self, conjunto: Conjunto, abrir_coleta: Callable[[], Coleta[Cadastro]],
        gravar: Callable[[int, Contagem, Iterable[Cadastro]], None],
    ) -> list[Cadastro] | None:
        codigo = self._repositorio.iniciar(conjunto, self._fonte.origem)
        contagem = Contagem()
        referencia = self._fonte.origem
        try:
            coleta = abrir_coleta()
            referencia = coleta.referencia
            registros = _unicos(coleta, contagem, lambda linha: linha.codigo)
            if not registros:
                raise ValueError("Cadastro vazio.")
            if conjunto == "categorias" and len({linha.nome for linha in registros}) != len(registros):
                raise ValueError("Catálogo contém categorias de mesmo nome e códigos diferentes.")
            gravar(codigo, contagem, registros)
        except (ValueError, FalhaPublicacao) as erro:
            self._repositorio.progresso(
                codigo, contagem, {"erro": str(erro), "referencia": referencia}, "falha",
            )
            logger.error("%s: %s", conjunto, erro)
            return None
        return registros

    def _importar_despesas(self, periodo: Periodo, categorias: dict[str, str]) -> bool:
        codigo = self._repositorio.iniciar("despesas", self._fonte.origem, periodo)
        total = Contagem()
        detalhes = {}
        confirmados = vazios = 0
        for deputado in DEPUTADOS:
            for mes in range(periodo.inicio.month, periodo.fim.month + 1):
                status, contagem, detalhe = self._processar_competencia(
                    codigo, deputado, mes, categorias,
                )
                confirmados += status == "concluida"
                vazios += status == "parcial"
                total.processadas += contagem.processadas
                total.rejeitadas += contagem.rejeitadas
                detalhes[f"{deputado}/{ANO}-{mes:02}"] = {
                    "status": status, **asdict(contagem), "referencia": detalhe,
                }
        if confirmados == len(detalhes):
            status = "concluida"
        elif confirmados or vazios:
            status = "parcial"
        else:
            status = "falha"
        self._repositorio.progresso(codigo, total, detalhes, status)
        return status == "concluida"

    def _processar_competencia(
        self, codigo: int, deputado: int, mes: int, categorias: dict[str, str],
    ) -> tuple[Status, Contagem, str]:
        contagem = Contagem()
        registros: list[Despesa] = []
        ultima_rejeicao = ""
        referencia = self._fonte.origem
        status: Status
        try:
            coleta = self._fonte.despesas(deputado, mes, categorias)
            referencia = coleta.referencia
            for linha in coleta.linhas:
                contagem.processadas += 1
                if isinstance(linha, Rejeicao):
                    contagem.rejeitadas += 1
                    ultima_rejeicao = f"linha {contagem.processadas}: {linha.motivo}"
                else:
                    registros.append(linha)
            if ultima_rejeicao:
                raise ValueError(ultima_rejeicao)
            if registros:
                self._repositorio.publicar_despesas(codigo, deputado, mes, contagem, registros, referencia)
                return "concluida", contagem, referencia
            status = "parcial"
            detalhe = f"{referencia} — lista vazia; cobertura não confirmada."
        except (ValueError, FalhaPublicacao) as erro:
            status = "falha"
            detalhe = f"{referencia} — {erro}"
        self._repositorio.registrar_cobertura(codigo, deputado, mes, status, contagem, detalhe)
        logger.warning("%s", detalhe)
        return status, contagem, detalhe

    def importar_votacoes(self, periodo: Periodo) -> bool:
        codigo = self._repositorio.iniciar("votacoes_votos", self._fonte.origem, periodo)
        return self._publicar_votacoes(codigo, Retomada(periodo, Contagem(), None))

    def retomar_votacoes(self, codigo: int, hoje: date) -> bool:
        estado = self._repositorio.retomada(codigo, self._fonte.origem)
        if estado.periodo.fim > hoje:
            raise ValueError("Execução termina no futuro.")
        self._repositorio.progresso(codigo, estado.contagem, _detalhe_checkpoint(estado.checkpoint))
        return self._publicar_votacoes(codigo, estado)

    def _publicar_votacoes(self, codigo: int, estado: Retomada) -> bool:
        contagem = estado.contagem
        checkpoint = estado.checkpoint
        referencia = self._fonte.origem
        try:
            for janela in estado.periodo.janelas():
                inicio = janela.inicio.isoformat()
                if checkpoint and inicio < checkpoint.janela:
                    continue
                coleta = self._fonte.votacoes(janela)
                referencia = coleta.referencia
                votacoes = sorted(
                    _unicos(coleta, contagem, lambda linha: linha.codigo),
                    key=lambda linha: (linha.data, linha.codigo),
                )
                assinatura = _assinatura(votacoes)
                posicao = _posicao_retomada(checkpoint, inicio, assinatura)
                if not votacoes:
                    logger.info("Lista de votações vazia: %s", referencia)
                for indice, votacao in enumerate(votacoes[posicao:], start=posicao + 1):
                    coleta_votos = self._fonte.votos(votacao.codigo)
                    referencia = coleta_votos.referencia
                    antes = contagem.processadas
                    votos = _unicos(coleta_votos, contagem, lambda linha: linha.deputado)
                    novo = Checkpoint(
                        janela=inicio, assinatura=assinatura, posicao=indice, ultima_votacao=votacao.codigo,
                        publicados=(checkpoint.publicados if checkpoint else 0) + 1,
                        votos_vazios=(checkpoint.votos_vazios if checkpoint else 0)
                        + (contagem.processadas == antes),
                    )
                    self._repositorio.publicar_votacao(codigo, votacao, votos, contagem, novo, referencia)
                    checkpoint = novo
        except (ValueError, FalhaPublicacao, KeyboardInterrupt) as erro:
            # O lote pode ter sido confirmado antes de uma interrupção atualizar a variável local.
            checkpoint = self._repositorio.checkpoint_confirmado(codigo)
            mensagem = str(erro) or "Carga interrompida."
            self._repositorio.progresso(
                codigo, contagem, _detalhe_checkpoint(checkpoint, referencia=referencia, erro=mensagem),
                "parcial" if checkpoint else "falha",
            )
            logger.error("%s — %s. Para retomar: python -m ingestao.src --retomar %s",
                         referencia, mensagem, codigo)
            return False
        self._repositorio.progresso(codigo, contagem, _detalhe_checkpoint(checkpoint), "concluida")
        return True


def _unicos(coleta: Coleta[Registro | None], contagem: Contagem,
            chave: Callable[[Registro], Chave]) -> list[Registro]:
    registros: dict[Chave, Registro] = {}
    for linha in coleta.linhas:
        contagem.processadas += 1
        if isinstance(linha, Rejeicao):
            contagem.rejeitadas += 1
            raise ValueError(linha.motivo)
        if linha is None:
            continue
        codigo = chave(linha)
        if codigo in registros and registros[codigo] != linha:
            contagem.rejeitadas += 1
            raise ValueError(f"Registros conflitantes para o código {codigo}.")
        registros[codigo] = linha
    return list(registros.values())


def _assinatura(votacoes: list[Votacao]) -> str:
    # NamedTuple mantém a serialização como arrays, igual à usada pelo script original.
    dados = json.dumps(votacoes, default=str, ensure_ascii=False)
    return hashlib.sha256(dados.encode()).hexdigest()


def _posicao_retomada(checkpoint: Checkpoint | None, inicio: str, assinatura: str) -> int:
    if checkpoint and checkpoint.janela == inicio:
        if checkpoint.assinatura == assinatura:
            return checkpoint.posicao
        logger.info("Listagem mudou; reprocessando a janela %s.", inicio)
    return 0


def _detalhe_checkpoint(checkpoint: Checkpoint | None, **detalhes: str) -> dict:
    return {"checkpoint": asdict(checkpoint) if checkpoint else {}, **detalhes}
