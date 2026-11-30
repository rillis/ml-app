"""Aba Estoque: movimentos (adicionar e remover) com um banco falso em memória e as rotas."""
from contextlib import contextmanager

import pytest

from app.estoque import rotas


class _Cursor:
    def __init__(self, banco):
        self.banco, self.resultado = banco, None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def execute(self, sql, args=None):
        b = self.banco
        if sql.startswith('SELECT qtd FROM estoque'):
            self.resultado = [{'qtd': b.estoque[args[0]]}] if args[0] in b.estoque else []
        elif sql.startswith('UPDATE estoque'):
            b.estoque[args[2]] = args[0]
        elif sql.startswith('INSERT INTO estoque'):
            b.estoque[args[0]] = args[2]
        elif sql.startswith('INSERT INTO historico'):
            b.historico.append(tuple(args))
        elif sql.startswith('SELECT sku, qtd FROM estoque'):
            self.resultado = [{'sku': k, 'qtd': v} for k, v in b.estoque.items()]
        else:
            raise AssertionError(sql)

    def fetchone(self):
        return (self.resultado or [None])[0]

    def fetchall(self):
        return self.resultado or []


class _Banco:
    def __init__(self, estoque=None):
        self.estoque, self.historico = dict(estoque or {}), []

    def cursor(self):
        return _Cursor(self)


@pytest.fixture()
def banco(monkeypatch):
    b = _Banco({'KA-250': 3, 'A&B<1>': 2})

    @contextmanager
    def abrir(nome):
        assert nome == 'ml_estoque'
        yield b
    monkeypatch.setattr(rotas.db, 'conectar', abrir)
    monkeypatch.setattr(rotas.db, 'transacao', abrir)
    return b


def test_adicionar_sku_novo_e_existente(banco):
    assert rotas.movimentar(banco, 'adicionar', 'KF-1', 2) == {'success': True}
    assert rotas.movimentar(banco, 'adicionar', 'KA-250', 1) == {'success': True}
    assert banco.estoque['KF-1'] == 2 and banco.estoque['KA-250'] == 4
    assert banco.historico == [('rillis', 'ADD', 'KF-1', 2, 0), ('rillis', 'ADD', 'KA-250', 1, 3)]


def test_remover_mais_do_que_tem_tira_so_o_que_tem(banco):
    assert rotas.movimentar(banco, 'remover', 'KA-250', 5) == {'success': True, 'removido': 3, 'pedido': 5}
    assert banco.estoque['KA-250'] == 0
    assert banco.historico == [('rillis', 'REM', 'KA-250', 3, 3)]
    with pytest.raises(rotas.Recusado):
        rotas.movimentar(banco, 'remover', 'KA-250', 1)


def test_rotas_mover(cliente, banco):
    r = cliente.post('/estoque/api/remover', json={'sku': ' ka-250 ', 'qtd': '2'})
    assert r.get_json() == {'success': True, 'removido': 2, 'pedido': 2}
    assert cliente.post('/estoque/api/adicionar', json={'sku': '', 'qtd': 1}).get_json() == {'error': 'Dados inválidos'}
    assert cliente.post('/estoque/api/adicionar', json={'sku': 'X', 'qtd': 0}).status_code == 400
    r = cliente.post('/estoque/api/remover', json={'sku': 'NAO-TEM', 'qtd': 1})
    assert r.status_code == 409 and r.get_json()['error'] == 'Este item já está sem estoque.'
    assert cliente.post('/estoque/api/apagar', json={'sku': 'X', 'qtd': 1}).status_code == 404


def test_listar_sem_escapar(cliente, banco):
    dados = cliente.get('/estoque/api/listar').get_json()
    assert {'sku': 'A&B<1>', 'qtd': 2} in dados  # quem escapa é a tela


def test_pagina_com_sugestoes(cliente):
    html = cliente.get('/estoque/').get_data(as_text=True)
    assert html.count('<option value=') == len(rotas.skus_sugeridos()) > 400
    assert 'href="/estoque/" aria-current="page"' in html
