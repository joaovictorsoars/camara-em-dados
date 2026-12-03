BEGIN;
CREATE SCHEMA camara_em_dados;
SET LOCAL search_path TO camara_em_dados, public;
 
CREATE TABLE execucao_carga (
    id_execucao BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conjunto TEXT NOT NULL,
    origem TEXT NOT NULL,
    periodo_inicio DATE,
    periodo_fim DATE,
    inicio_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    fim_em TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'em_andamento',
    quantidade_processada BIGINT NOT NULL DEFAULT 0,
    quantidade_rejeitada BIGINT NOT NULL DEFAULT 0,
    detalhe_resultado TEXT,
    CONSTRAINT ck_exec_conjunto CHECK (
        conjunto IN ('deputados', 'categorias',
                     'despesas', 'votacoes_votos')),
    CONSTRAINT ck_exec_origem CHECK (btrim(origem) <> ''),
    CONSTRAINT ck_exec_periodo CHECK (
        (periodo_inicio IS NULL AND periodo_fim IS NULL)
        OR (periodo_inicio IS NOT NULL AND periodo_fim IS NOT NULL
            AND periodo_inicio <= periodo_fim)),
    CONSTRAINT ck_exec_status CHECK (
        status IN ('em_andamento', 'concluida', 'parcial', 'falha')),
    CONSTRAINT ck_exec_horarios CHECK (
        (status = 'em_andamento' AND fim_em IS NULL)
        OR (status <> 'em_andamento' AND fim_em IS NOT NULL
            AND fim_em >= inicio_em)),
    CONSTRAINT ck_exec_contagens CHECK (
        quantidade_processada >= 0 AND quantidade_rejeitada >= 0
        AND quantidade_rejeitada <= quantidade_processada)
);
 
CREATE TABLE deputado (
    id_deputado BIGINT PRIMARY KEY,
    nome TEXT NOT NULL,
    sigla_partido TEXT,
    sigla_uf VARCHAR(2),
    id_execucao BIGINT NOT NULL,
    CONSTRAINT ck_deputado_id CHECK (id_deputado > 0),
    CONSTRAINT ck_deputado_nome CHECK (btrim(nome) <> ''),
    CONSTRAINT ck_deputado_uf CHECK (
        sigla_uf IS NULL OR sigla_uf ~ '^[A-Z]{2}$'),
    CONSTRAINT fk_deputado_execucao FOREIGN KEY (id_execucao)
        REFERENCES execucao_carga (id_execucao) ON DELETE RESTRICT
);
 
CREATE TABLE categoria_despesa (
    id_categoria TEXT PRIMARY KEY,
    descricao TEXT NOT NULL,
    id_execucao BIGINT NOT NULL,
    CONSTRAINT ck_categoria_id CHECK (btrim(id_categoria) <> ''),
    CONSTRAINT ck_categoria_descricao CHECK (btrim(descricao) <> ''),
    CONSTRAINT fk_categoria_execucao FOREIGN KEY (id_execucao)
        REFERENCES execucao_carga (id_execucao) ON DELETE RESTRICT
);
 
CREATE TABLE cobertura_despesa (
    id_deputado BIGINT NOT NULL,
    ano SMALLINT NOT NULL,
    mes SMALLINT NOT NULL,
    id_execucao BIGINT,
    id_ultima_tentativa BIGINT NOT NULL,
    status TEXT NOT NULL DEFAULT 'em_andamento',
    quantidade_processada BIGINT NOT NULL DEFAULT 0,
    quantidade_rejeitada BIGINT NOT NULL DEFAULT 0,
    detalhe_resultado TEXT,
    CONSTRAINT pk_cobertura_despesa PRIMARY KEY
        (id_deputado, ano, mes),
    CONSTRAINT fk_cobertura_execucao FOREIGN KEY (id_execucao)
        REFERENCES execucao_carga (id_execucao) ON DELETE RESTRICT,
    CONSTRAINT fk_cobertura_tentativa FOREIGN KEY (id_ultima_tentativa)
        REFERENCES execucao_carga (id_execucao) ON DELETE RESTRICT,
    CONSTRAINT fk_cobertura_deputado FOREIGN KEY (id_deputado)
        REFERENCES deputado (id_deputado) ON DELETE RESTRICT,
    CONSTRAINT ck_cobertura_ano CHECK (ano BETWEEN 2024 AND 2026),
    CONSTRAINT ck_cobertura_mes CHECK (mes BETWEEN 1 AND 12),
    CONSTRAINT ck_cobertura_status CHECK (
        status IN ('em_andamento', 'concluida', 'parcial', 'falha')),
    CONSTRAINT ck_cobertura_contagens CHECK (
        quantidade_processada >= 0 AND quantidade_rejeitada >= 0
        AND quantidade_rejeitada <= quantidade_processada),
    -- Lista vazia e rejeicoes nao confirmam cobertura integral.
    CONSTRAINT ck_cobertura_concluida CHECK (
        status <> 'concluida'
        OR (quantidade_processada > 0 AND quantidade_rejeitada = 0
            AND id_execucao IS NOT NULL
            AND id_execucao = id_ultima_tentativa))
);
 
CREATE TABLE despesa (
    id_lancamento BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_deputado BIGINT NOT NULL,
    id_categoria TEXT NOT NULL,
    cod_documento TEXT,
    ano SMALLINT NOT NULL,
    mes SMALLINT NOT NULL,
    valor_documento NUMERIC NOT NULL,
    valor_liquido NUMERIC NOT NULL,
    CONSTRAINT ck_despesa_ano CHECK (ano BETWEEN 2024 AND 2026),
    CONSTRAINT ck_despesa_mes CHECK (mes BETWEEN 1 AND 12),
    CONSTRAINT ck_despesa_valores_finitos CHECK (
        valor_documento NOT IN ('NaN'::numeric, 'Infinity'::numeric,
                               '-Infinity'::numeric)
        AND valor_liquido NOT IN ('NaN'::numeric, 'Infinity'::numeric,
                                 '-Infinity'::numeric)),
    CONSTRAINT fk_despesa_deputado FOREIGN KEY (id_deputado)
        REFERENCES deputado (id_deputado) ON DELETE RESTRICT,
    CONSTRAINT fk_despesa_categoria FOREIGN KEY (id_categoria)
        REFERENCES categoria_despesa (id_categoria) ON DELETE RESTRICT,
    CONSTRAINT fk_despesa_cobertura FOREIGN KEY
        (id_deputado, ano, mes)
        REFERENCES cobertura_despesa
            (id_deputado, ano, mes) ON DELETE RESTRICT
);
 
CREATE TABLE votacao (
    id_votacao TEXT PRIMARY KEY,
    data DATE NOT NULL,
    sigla_orgao TEXT NOT NULL,
    descricao TEXT,
    id_execucao BIGINT NOT NULL,
    CONSTRAINT ck_votacao_id CHECK (btrim(id_votacao) <> ''),
    CONSTRAINT ck_votacao_orgao CHECK (btrim(sigla_orgao) <> ''),
    CONSTRAINT ck_votacao_data CHECK (
        data >= DATE '2024-01-01' AND data < DATE '2027-01-01'),
    CONSTRAINT fk_votacao_execucao FOREIGN KEY (id_execucao)
        REFERENCES execucao_carga (id_execucao) ON DELETE RESTRICT
);
 
CREATE TABLE voto (
    id_deputado BIGINT NOT NULL,
    id_votacao TEXT NOT NULL,
    tipo_voto TEXT NOT NULL,
    data_registro_voto TIMESTAMP WITHOUT TIME ZONE,
    id_execucao BIGINT NOT NULL,
    CONSTRAINT pk_voto PRIMARY KEY (id_deputado, id_votacao),
    CONSTRAINT ck_voto_tipo CHECK (btrim(tipo_voto) <> ''),
    CONSTRAINT fk_voto_deputado FOREIGN KEY (id_deputado)
        REFERENCES deputado (id_deputado) ON DELETE RESTRICT,
    CONSTRAINT fk_voto_votacao FOREIGN KEY (id_votacao)
        REFERENCES votacao (id_votacao) ON DELETE RESTRICT,
    CONSTRAINT fk_voto_execucao FOREIGN KEY (id_execucao)
        REFERENCES execucao_carga (id_execucao) ON DELETE RESTRICT
);
 
-- Indices adicionais aos criados automaticamente pelas PKs.
CREATE INDEX idx_despesa_deputado_competencia
    ON despesa (id_deputado, ano, mes);
CREATE INDEX idx_votacao_data_id
    ON votacao (data, id_votacao);
CREATE INDEX idx_voto_votacao_deputado
    ON voto (id_votacao, id_deputado);
CREATE INDEX idx_execucao_conjunto_inicio
    ON execucao_carga (conjunto, inicio_em DESC);
 
COMMENT ON TABLE cobertura_despesa IS
    'Estado vigente por deputado/competencia; historico geral em execucao_carga.';
COMMENT ON COLUMN cobertura_despesa.id_execucao IS
    'Ultima publicacao confirmada; NULL quando o recorte nunca foi publicado.';
COMMENT ON COLUMN cobertura_despesa.id_ultima_tentativa IS
    'Ultima tentativa, mesmo com falha; nao substitui a proveniencia publicada.';
COMMENT ON COLUMN despesa.cod_documento IS
    'Identificador textual da fonte, sem presuncao de unicidade.';
COMMENT ON COLUMN voto.data_registro_voto IS
    'Horario literal publicado sem fuso; nao presumir UTC.';
COMMENT ON COLUMN deputado.id_execucao IS
    'Ultima execucao que inseriu ou atualizou o registro vigente.';

COMMIT;
