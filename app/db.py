"""Banco MySQL das abas em Flask (o mesmo do PHP: DB_HOST, DB_PORT, DB_USER e DB_PASS).

    with conectar('ml_estoque') as con:          # fecha no fim
        linhas = consultar(con, 'SELECT ...', [args])

    with transacao('ml_estoque') as con:         # commit no fim, rollback se der erro
        con.cursor().execute('UPDATE ...', [args])
"""
from contextlib import contextmanager

import pymysql
import pymysql.cursors

from app import config


class ErroBanco(Exception):
    """Não deu para falar com o banco (a página mostra uma mensagem em vez do erro do driver)."""


def _abrir(banco, autocommit=False):
    try:
        return pymysql.connect(host=config.DB_HOST, port=config.DB_PORT, user=config.DB_USER,
                               password=config.DB_PASS, database=banco, charset='utf8mb4',
                               cursorclass=pymysql.cursors.DictCursor, connect_timeout=10, autocommit=autocommit)
    except pymysql.MySQLError as e:
        raise ErroBanco(f'Erro de conexão com o banco ({banco})') from e


@contextmanager
def conectar(banco, autocommit=False):
    """autocommit=True: cada comando grava na hora (transações só com con.begin() e con.commit())."""
    con = _abrir(banco, autocommit)
    try:
        yield con
    finally:
        con.close()


@contextmanager
def transacao(banco):
    with conectar(banco) as con:
        try:
            yield con
            con.commit()
        except BaseException:
            con.rollback()
            raise


def consultar(con, sql, args=None):
    with con.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def um(con, sql, args=None):
    with con.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchone()
