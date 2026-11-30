"""Aba Full: uma linha por anúncio, estoque dividido e o formato da API."""
import json
from datetime import date, datetime

from app.full import rotas


class _Con:
    def __init__(self, respostas):
        self.respostas = respostas

    def cursor(self):
        con = self

        class C:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                pass

            def execute(s, sql, args=None):
                s.r = next((v for k, v in con.respostas.items() if k in sql), [])

            def fetchone(s):
                return s.r[0] if s.r else None

            def fetchall(s):
                return s.r
        return C()


def test_dados_uma_linha_por_anuncio_e_estoque_dividido():
    anuncios = [{'id': 'MLB1', 'variacao': None, 'sku': 'KA-1', 'titulo': 'A', 'status': 'active', 'sub_status': None},
                {'id': 'MLB2', 'variacao': None, 'sku': 'KA-1', 'titulo': 'B', 'status': 'paused', 'sub_status': 'out_of_stock'}]
    con = _Con({
        'MAX(atualizado_em)': [{'m': datetime(2026, 11, 30, 13, 12, 18)}],
        'FROM full_anuncios': [{'inventory_id': 'INV', 'disponivel': 5, 'indisponivel': 1, 'anuncios': json.dumps(anuncios)}],
        'FROM itens': [{'anuncio': 'MLB1', 'variacao': None, 'dia': date(2026, 11, 29), 'unidades': 2}],
        'ml_estoque.estoque': [{'sku': 'ka-1', 'qtd': 3}],
        'FROM sincronizacoes': [{'m': datetime(2026, 11, 30, 13, 12, 15)}],
    })
    d = rotas.dados(con)
    assert [(a['anuncio'], a['ativo'], a['compartilha']) for a in d['anuncios']] == [('MLB1', True, ['MLB2']), ('MLB2', False, ['MLB1'])]
    assert d['anuncios'][1]['subStatus'] == 'out_of_stock' and d['anuncios'][0]['disponivel'] == 5
    assert d['vendas'] == [['MLB1', None, '2026-11-29', 2]]
    assert d['local'] == {'KA-1': 3}
    assert d['sincronizacao'] == {'ultima_ok': '2026-11-30 13:12:15', 'estoque_em': '2026-11-30 13:12:18'}


def test_pagina(cliente):
    html = cliente.get('/full/').get_data(as_text=True)
    assert "fetch('/full/api/dados')" in html and "fetch('/projecao/api/atualizar'" in html
    assert 'href="/full/" aria-current="page"' in html
