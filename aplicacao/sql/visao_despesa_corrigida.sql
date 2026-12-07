CREATE OR REPLACE VIEW camara_em_dados.despesa_corrigida AS
SELECT id_lancamento,
       id_deputado,
       id_categoria,
       cod_documento,
       ano,
       mes,
       valor_documento,
       CASE WHEN valor_documento > 0 AND valor_liquido < 0
            THEN -valor_liquido ELSE valor_liquido END AS valor_liquido,
       valor_liquido AS valor_liquido_fonte,
       (valor_documento > 0 AND valor_liquido < 0)    AS sinal_corrigido
FROM camara_em_dados.despesa;

COMMENT ON VIEW camara_em_dados.despesa_corrigida IS
  'despesa com valor_liquido normalizado; valor_liquido_fonte guarda o valor original da API.';