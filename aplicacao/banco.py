import os

import pandas as pd
import psycopg
from psycopg.rows import dict_row

DSN = os.getenv(
    "DATABASE_URL",
    "postgresql://camara:camara_local@localhost:5432/camara_em_dados",
)


def consultar(sql, params=None):
    with psycopg.connect(DSN, row_factory=dict_row,
                         options="-c search_path=camara_em_dados,public") as conn:
        linhas = conn.execute(sql, params or {}).fetchall()
    return pd.DataFrame(linhas)