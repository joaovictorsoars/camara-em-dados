# Câmara em Dados

Banco de dados PostgreSQL que relaciona as **despesas da cota parlamentar (CEAP)** com os **votos nominais** de deputados federais, a partir da API de Dados Abertos da Câmara dos Deputados (v2). Inclui a ingestão (Python), o esquema do banco e um painel em Streamlit.

Projeto da disciplina IMD0401 – Banco de Dados (UFRN, 2026.2).

## Recorte

- Deputados: **10 deputados fixos**, definidos em `ingestao/src/dominio.py`.
- Os dados podem ser carregados uma vez e usados **offline**.

## Estrutura

```
compose.yaml                  PostgreSQL em Docker
ingestao.conf                 configuração da ingestão
sql/ddl.sql                   esquema do banco (schema camara_em_dados)
ingestao/                     carga dos dados da API para o banco
aplicacao/
  app.py                      painel Streamlit
  banco.py                    acesso ao banco (somente leitura)
  requirements.txt
  sql/visao_despesa_corrigida.sql   visão com o sinal do valor líquido corrigido
  .streamlit/config.toml      tema do painel
```

## Requisitos

- Docker e Docker Compose
- Python 3.11 ou superior

## Como rodar

Execute os comandos na raiz do projeto.

**1. Subir o banco**
```bash
docker compose up -d
```
O PostgreSQL fica na porta 5432 (usuário `camara`, banco `camara_em_dados`). Se a porta já estiver ocupada, pare o outro contêiner que a usa.

**2. Criar as tabelas**
```bash
docker compose exec -T postgres psql -U camara -d camara_em_dados < sql/ddl.sql
```
Rode uma vez. Em um banco que já tem as tabelas, o comando acusa que elas já existem.

**3. Criar o ambiente Python**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r ingestao/requirements.txt -r aplicacao/requirements.txt
```

**4. Carregar os dados**
```bash
python -m ingestao.src --inicio 2026-02 --fim 2026-11
```
Leva cerca de 2 horas. Para um teste rápido, carregue um mês só: `--inicio 2026-10 --fim 2026-10`. Se a carga for interrompida, use a opção `--retomar` para continuar de onde parou.

**5. Criar a visão com o valor líquido corrigido**
```bash
docker compose exec -T postgres psql -U camara -d camara_em_dados < aplicacao/sql/visao_despesa_corrigida.sql
```

**6. Abrir o painel**
```bash
cd aplicacao
streamlit run app.py
```
Acesse http://localhost:8501.

## Painel

Filtros na barra lateral (período e deputados) e cinco abas:

| Aba | O que mostra |
|---|---|
| Visão geral | gasto por deputado, categorias, evolução mensal e mapa deputado × mês |
| Gasto × votos | comparação entre deputados e como cada um votou |
| Cada deputado | resumo individual mês a mês |
| Votos | lista de votos com filtros |
| Dados da carga | o que foi carregado e onde há lacunas |

Cada tela mostra o SQL enviado ao banco, em "SQL enviado ao banco".

## Decisões e observações sobre os dados

- **Sinal do valor líquido.** A API entrega `valorLiquido` com o sinal invertido em parte dos lançamentos (por exemplo, documento de R$ 5.241,30, glosa de R$ 4,80 e líquido de −R$ 5.236,50). A tabela `despesa` guarda o valor **como veio da fonte**; a visão `despesa_corrigida` normaliza o sinal quando `valor_documento > 0` e `valor_liquido < 0`, e preserva o original em `valor_liquido_fonte`. O painel lê sempre a visão. A regra é uma inferência feita sobre os dados observados.
- **Meses sem dados não são gasto zero.** A tabela `cobertura_despesa` registra o que foi confirmado; um mês vazio ou incompleto aparece como lacuna, nunca como zero.
- **Despesas e votos são consultados separadamente** e só depois combinados por deputado e mês, para que um JOIN direto não multiplique as linhas e distorça os totais.
- **Ausência de voto não é ausência na sessão.** Só entram votações com votos nominais registrados.
- Os dados vêm da API oficial: https://dadosabertos.camara.leg.br/

## Esquema do banco

Schema `camara_em_dados`, sete tabelas: `execucao_carga`, `deputado`, `categoria_despesa`, `cobertura_despesa`, `despesa`, `votacao` e `voto`, mais a visão `despesa_corrigida`. O DDL completo está em `sql/ddl.sql`.

## Grupo

Preencha com os nomes e as matrículas.
