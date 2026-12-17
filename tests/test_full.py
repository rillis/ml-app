"""Aba Full: uma linha por anúncio, estoque dividido e o formato da API."""
import json
from datetime import date, datetime

from app.full import lote, rotas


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
        'MAX(COALESCE(lido_em': [{'m': datetime(2026, 11, 30, 13, 12, 18)}],
        'MAX(foto_em)': [{'m': None}],
        'full_lote_antigo': [{'inventory_id': 'INV', 'qtd': 4, 'vendidas': 1, 'acabou_em': None, 'avisado_em': None,
                              'preco_mudado_em': None}],
        'full_avisos': [{'criado_em': datetime(2026, 11, 30, 13, 12, 18), 'inventory_id': 'INV', 'tipo': 'entrou', 'qtd': 3,
                         'anuncio': 'MLB1', 'sku': 'KA-1'}],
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
    assert d['lote'] == {'INV': {'qtd': 4, 'vendidas': 1, 'acabouEm': None, 'avisadoEm': None, 'precoMudadoEm': None}}
    assert d['avisos'][0]['tipo'] == 'entrou' and d['avisos'][0]['qtd'] == 3 and d['fotoEm'] is None


def test_pagina(cliente):
    html = cliente.get('/full/').get_data(as_text=True)
    assert "fetch('/full/api/dados')" in html and "fetch('/projecao/api/atualizar'" in html
    assert 'href="/full/" aria-current="page"' in html


T0 = datetime(2026, 12, 17, 10, 0)


def test_vendidas_por_variacao_e_anuncio_inteiro():
    vendas = [('MLB1', 11, datetime(2026, 12, 17, 11), 2), ('MLB1', 12, datetime(2026, 12, 17, 11), 5),
              ('MLB2', None, datetime(2026, 12, 17, 12), 1), ('MLB2', None, datetime(2026, 12, 17, 9), 7)]
    assert lote.vendidas(vendas, [{'id': 'MLB1', 'variacao': 11}], T0) == 2
    assert lote.vendidas(vendas, [{'id': 'MLB1', 'variacao': 11}, {'id': 'MLB2', 'variacao': None}], T0) == 3


def test_avisos_entrada_conta_vendas_no_meio_e_ignora_indisponivel_virando_disponivel():
    linhas = {'A': {'anuncio': 'MLB1', 'sku': 'X', 'anuncios': [{'id': 'MLB1', 'variacao': None}]},
              'B': {'anuncio': 'MLB2', 'sku': 'Y', 'anuncios': [{'id': 'MLB2', 'variacao': None}]},
              'C': {'anuncio': 'MLB3', 'sku': 'Z', 'anuncios': [{'id': 'MLB3', 'variacao': None}]},
              'D': {'anuncio': 'MLB4', 'sku': 'W', 'anuncios': [{'id': 'MLB4', 'variacao': None}]}}
    anteriores = {'A': {'disponivel': 5, 'indisponivel': 0, 'lido_em': T0},
                  'B': {'disponivel': 2, 'indisponivel': 3, 'lido_em': T0},
                  'C': {'disponivel': 2, 'indisponivel': 0, 'lido_em': T0}}
    estoques = {'A': (17, 0), 'B': (5, 0), 'C': (0, 0), 'D': (10, 0)}
    vendas = [('MLB1', None, datetime(2026, 12, 17, 12), 3), ('MLB3', None, datetime(2026, 12, 17, 12), 2)]
    avisos = lote.avisos_de_estoque(anteriores, linhas, estoques, vendas, T0)
    assert sorted((a['inventory_id'], a['tipo'], a['qtd']) for a in avisos) == [
        ('A', 'entrou', 15), ('C', 'zerou', None), ('D', 'entrou', 10)]
    assert lote.avisos_de_estoque({}, linhas, estoques, vendas, T0) == []


def test_preco_subiu_so_quando_todos_os_anuncios_sobem():
    foto = [{'id': 'MLB1', 'preco': 100.0}, {'id': 'MLB2', 'preco': 110.0}]
    assert lote.preco_subiu(foto, {'MLB1': 120.0, 'MLB2': 130.0})
    assert not lote.preco_subiu(foto, {'MLB1': 120.0, 'MLB2': 110.0})
    assert not lote.preco_subiu(foto, {'MLB1': 90.0, 'MLB2': 130.0})
    assert lote.preco_subiu(foto, {'MLB1': 120.0})  # o outro saiu do Full
    assert not lote.preco_subiu(foto, {})


def test_conferir_marca_o_fim_e_avisa_uma_vez(monkeypatch):
    escritos, enviados = [], []

    class Cur:
        def __enter__(s):
            return s

        def __exit__(s, *a):
            pass

        def execute(s, sql, args=None):
            escritos.append((sql, args))

    class Con:
        def cursor(s):
            return Cur()

    lotes = [{'inventory_id': 'A', 'foto_em': T0, 'qtd': 3, 'acabou_em': None, 'avisado_em': None, 'preco_mudado_em': None,
              'anuncios': json.dumps([{'id': 'MLB1', 'variacao': None, 'sku': 'X', 'preco': 100.0}])},
             {'inventory_id': 'B', 'foto_em': T0, 'qtd': 5, 'acabou_em': None, 'avisado_em': None, 'preco_mudado_em': None,
              'anuncios': json.dumps([{'id': 'MLB2', 'variacao': None, 'sku': 'Y', 'preco': 50.0}])}]
    monkeypatch.setattr(lote.db, 'consultar', lambda con, sql, args=None: lotes if 'full_lote_antigo' in sql else (
        [{'anuncios': json.dumps([{'id': 'MLB1', 'preco': 100.0}, {'id': 'MLB2', 'preco': 50.0}])}] if 'full_anuncios' in sql else
        [{'anuncio': 'MLB1', 'variacao': None, 'data_venda': datetime(2026, 12, 18), 'qtd': 3},
         {'anuncio': 'MLB2', 'variacao': None, 'data_venda': datetime(2026, 12, 18), 'qtd': 1}]))
    monkeypatch.setattr(lote.config, 'FULL_DISCORD_WEBHOOK', 'http://webhook')
    monkeypatch.setattr(lote.config, 'FULL_DISCORD_CARGO', '123')
    monkeypatch.setattr(lote.discord, 'enviar', lambda w, corpo: enviados.append(corpo) or True)
    assert lote.conferir(Con()) == {'lotes': 2, 'acabaram': 1}
    assert len(enviados) == 1 and enviados[0]['content'] == '<@&123>' and 'MLB1' in enviados[0]['embeds'][0]['description']
    assert 'MLB2' not in enviados[0]['embeds'][0]['description']
    assert any("'lote_antigo'" in sql for sql, _ in escritos)
    assert any('SET avisado_em' in sql and args[1:] == ['A'] for sql, args in escritos)


def test_lote_zerado_na_foto_nunca_acaba(monkeypatch):
    lotes = [{'inventory_id': 'Z', 'foto_em': T0, 'qtd': 0, 'acabou_em': None, 'avisado_em': None, 'preco_mudado_em': None,
              'anuncios': json.dumps([{'id': 'MLB9', 'variacao': None, 'sku': 'Q', 'preco': 10.0}])}]
    monkeypatch.setattr(lote.db, 'consultar', lambda con, sql, args=None: lotes if 'full_lote_antigo' in sql else [])

    class Con:
        def cursor(s):
            class C:
                def __enter__(c):
                    return c

                def __exit__(c, *a):
                    pass

                def execute(c, sql, args=None):
                    assert 'lote_antigo' not in sql or 'UPDATE' in sql
            return C()
    assert lote.conferir(Con()) == {'lotes': 1, 'acabaram': 0}
