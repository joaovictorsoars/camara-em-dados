"""Consumo e validação da API de Dados Abertos da Câmara dos Deputados."""

import json
import logging
import re
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from email.utils import parsedate_to_datetime
from http.client import IncompleteRead
from typing import TypeVar
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from .dominio import (
    ANO,
    DEPUTADOS,
    Categoria,
    Coleta,
    Deputado,
    Despesa,
    Periodo,
    Rejeicao,
    Votacao,
    Voto,
)

API = "https://dadosabertos.camara.leg.br/api/v2"
ORIGEM = f"Câmara dos Deputados — {API}"
Registro = TypeVar("Registro")
logger = logging.getLogger(__name__)


def endereco(caminho: str, **parametros: str | int | date) -> str:
    return API + caminho + ("?" + urlencode(parametros) if parametros else "")


def obter(url: str) -> object:
    pedido = Request(url, headers={
        "Accept": "application/json", "User-Agent": "camara-em-dados/1.0",
    })
    for tentativa in range(1, 5):
        espera = 2 ** (tentativa - 1)
        try:
            with urlopen(pedido, timeout=30) as resposta:
                resultado = json.load(resposta, parse_float=Decimal, parse_constant=Decimal)
            time.sleep(0.2)
            return resultado
        except HTTPError as erro:
            retry_after = erro.headers.get("Retry-After")
            erro.close()
            if erro.code not in {429, 500, 502, 503, 504} or tentativa == 4:
                raise ValueError(f"HTTP {erro.code} em {url}") from erro
            if retry_after:
                try:
                    prazo = (int(retry_after) if retry_after.isdecimal() else
                             (parsedate_to_datetime(retry_after) - datetime.now(UTC)).total_seconds())
                    espera = max(espera, prazo)
                except (ValueError, TypeError, OverflowError):
                    pass
        except (URLError, OSError, IncompleteRead) as erro:
            if tentativa == 4:
                raise ValueError(f"Falha de rede em {url}: {erro}") from erro
        if espera > 300:
            raise ValueError(f"API solicitou espera de {espera:.0f}s em {url}; tente mais tarde.")
        logger.warning("Nova tentativa em %.0fs: %s", espera, url)
        time.sleep(espera)
    raise RuntimeError("Laço de tentativas HTTP terminou sem resposta.")


def _objeto(valor: object) -> dict:
    if not isinstance(valor, dict):
        raise ValueError("Objeto JSON esperado.")
    return valor


def _chave_pagina(url: str) -> tuple[str, str, str, tuple[tuple[str, str], ...]]:
    partes = urlsplit(url)
    return partes.scheme, partes.netloc, partes.path, tuple(sorted(parse_qsl(partes.query)))


def _texto(valor: object, campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip() or "\0" in valor:
        raise ValueError(f"{campo}: texto obrigatório ou inválido.")
    return valor.strip()


def _texto_opcional(valor: object, campo: str) -> str | None:
    if valor is None or isinstance(valor, str) and not valor.strip():
        return None
    return _texto(valor, campo)


def _dinheiro(valor: object, campo: str) -> Decimal:
    if isinstance(valor, bool) or not isinstance(valor, (int, Decimal)):
        raise ValueError(f"{campo}: valor decimal finito obrigatório.")
    decimal = Decimal(valor)
    if not decimal.is_finite():
        raise ValueError(f"{campo}: valor decimal finito obrigatório.")
    return decimal


def _validar(linhas: Iterator[object], converter: Callable[[object], Registro]) -> Iterator[Registro | Rejeicao]:
    for linha in linhas:
        try:
            yield converter(linha)
        except ValueError as erro:
            yield Rejeicao(str(erro))


class Camara:
    origem = ORIGEM

    def linhas(self, url: str) -> Iterator[object]:
        origem = _chave_pagina(url)
        filtros = tuple(item for item in origem[3] if item[0] != "pagina")
        itens = dict(filtros).get("itens")
        visitadas = set()
        ultima = None
        proxima: str | None = url
        while proxima:
            url = proxima
            chave = _chave_pagina(url)
            if (chave in visitadas or chave[:3] != origem[:3]
                    or tuple(item for item in chave[3] if item[0] != "pagina") != filtros):
                raise ValueError(f"Paginação circular ou fora do recorte: {url}")
            visitadas.add(chave)
            resposta = _objeto(obter(url))
            dados, links = resposta.get("dados"), resposta.get("links")
            if not isinstance(dados, list) or not isinstance(links, list):
                raise ValueError(f"Resposta sem lista de dados ou links: {url}")
            navegacao = _links_paginacao(links, url)
            if "self" in navegacao and _chave_pagina(navegacao["self"]) != chave:
                raise ValueError(f"Paginação retornou uma página diferente da solicitada: {url}")
            proxima = navegacao.get("next")
            if itens is not None and dados:
                if not {"self", "last"} <= navegacao.keys():
                    raise ValueError(f"Paginação sem identificação ou indicação da última página: {url}")
                if len(dados) > int(itens) or proxima and len(dados) != int(itens):
                    raise ValueError(f"Paginação com quantidade inesperada de registros: {url}")
            if "last" in navegacao:
                esperada = _chave_pagina(navegacao["last"])
                if ultima is not None and esperada != ultima:
                    raise ValueError(f"Paginação mudou durante a coleta: {url}")
                ultima = esperada
            if (not dados and (proxima or len(visitadas) > 1)
                    or not proxima and ultima is not None and chave != ultima):
                raise ValueError(f"Paginação incompleta: {url}")
            if proxima:
                atual = dict(chave[3]).get("pagina", "1")
                seguinte = dict(_chave_pagina(proxima)[3]).get("pagina", "")
                if not atual.isdecimal() or not seguinte.isdecimal() or int(seguinte) != int(atual) + 1:
                    raise ValueError(f"Paginação fora de sequência: {url}")
            yield from dados

    def deputados(self) -> Coleta[Deputado]:
        def registros() -> Iterator[Deputado | Rejeicao]:
            for codigo in DEPUTADOS:
                url = endereco(f"/deputados/{codigo}")
                resposta = obter(url)
                try:
                    deputado = _objeto(_objeto(resposta).get("dados"))
                    atual = _objeto(deputado.get("ultimoStatus"))
                    if deputado.get("id") != codigo or atual.get("id") != codigo:
                        raise ValueError(f"Identidade do deputado {codigo} não confirmada.")
                    uf = _texto_opcional(atual.get("siglaUf"), "siglaUf")
                    if uf is not None and not re.fullmatch(r"[A-Z]{2}", uf):
                        raise ValueError(f"UF inválida para o deputado {codigo}.")
                    yield Deputado(codigo, _texto(atual.get("nome"), "nome"),
                                  _texto_opcional(atual.get("siglaPartido"), "siglaPartido"), uf)
                except ValueError as erro:
                    yield Rejeicao(f"{url} — {erro}")

        return Coleta(endereco("/deputados/{id}"), registros())

    def categorias(self) -> Coleta[Categoria]:
        url = endereco("/referencias/deputados/tipoDespesa")
        return Coleta(url, _validar(self.linhas(url), _categoria))

    def despesas(self, deputado: int, mes: int, categorias: dict[str, str]) -> Coleta[Despesa]:
        url = endereco(f"/deputados/{deputado}/despesas", ano=ANO, mes=mes, itens=100, pagina=1)
        return Coleta(url, _validar(
            self.linhas(url), lambda linha: _despesa(linha, deputado, mes, categorias)
        ))

    def votacoes(self, janela: Periodo) -> Coleta[Votacao]:
        url = endereco("/votacoes", dataInicio=janela.inicio, dataFim=janela.fim, itens=100, pagina=1)
        return Coleta(url, _validar(self.linhas(url), lambda linha: _votacao(linha, janela)))

    def votos(self, codigo: str) -> Coleta[Voto | None]:
        url = endereco(f"/votacoes/{quote(codigo, safe='')}/votos")
        return Coleta(url, _validar(self.linhas(url), lambda linha: _voto(linha, codigo)))


def _links_paginacao(links: list, url: str) -> dict[str, str]:
    navegacao = {}
    for link in links:
        link = _objeto(link)
        rel = link.get("rel")
        if rel in ("self", "next", "last"):
            if rel in navegacao:
                raise ValueError(f"Paginação ambígua: {url}")
            navegacao[rel] = urljoin(url, _texto(link.get("href"), "href"))
    return navegacao


def _categoria(valor: object) -> Categoria:
    linha = _objeto(valor)
    return Categoria(_texto(linha.get("cod"), "cod"), _texto(linha.get("nome"), "nome"))


def _despesa(valor: object, deputado: int, mes: int, categorias: dict[str, str]) -> Despesa:
    linha = _objeto(valor)
    if linha.get("ano") != ANO or linha.get("mes") != mes:
        raise ValueError("Despesa fora da competência consultada.")
    nome = _texto(linha.get("tipoDespesa"), "tipoDespesa")
    if nome not in categorias:
        raise ValueError(f"Categoria não localizada: {nome}")
    documento = linha.get("codDocumento")
    if type(documento) is int:
        documento = str(documento)
    return Despesa(
        deputado, categorias[nome], _texto_opcional(documento, "codDocumento"), ANO, mes,
        _dinheiro(linha.get("valorDocumento"), "valorDocumento"),
        _dinheiro(linha.get("valorLiquido"), "valorLiquido"),
    )


def _votacao(valor: object, janela: Periodo) -> Votacao:
    linha = _objeto(valor)
    codigo = _texto(linha.get("id"), "id da votação")
    data = date.fromisoformat(_texto(linha.get("data"), "data"))
    if not janela.inicio <= data <= janela.fim:
        raise ValueError(f"Votação {codigo} fora da janela consultada.")
    return Votacao(codigo, data, _texto(linha.get("siglaOrgao"), "siglaOrgao"),
                   _texto_opcional(linha.get("descricao"), "descricao"))


def _voto(valor: object, codigo: str) -> Voto | None:
    linha = _objeto(valor)
    deputado = _objeto(linha.get("deputado_")).get("id")
    if type(deputado) is not int or deputado <= 0:
        raise ValueError("deputado_.id: inteiro positivo obrigatório.")
    if deputado not in DEPUTADOS:
        return None
    tipo = _texto(linha.get("tipoVoto"), "tipoVoto")
    horario = _texto_opcional(linha.get("dataRegistroVoto"), "dataRegistroVoto")
    if horario is None:
        return Voto(deputado, codigo, tipo, None)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?", horario):
        raise ValueError("Horário de voto exige timestamp literal sem fuso.")
    return Voto(deputado, codigo, tipo, datetime.fromisoformat(horario))
