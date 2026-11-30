"""Cópia do ML (pedidos, Full e extintos), o cliente único do ML e a API da Projeção."""
import pytest

from app import ml, vendas
from app.vendas import extintos, full, pedidos


class _Gravador:
    def __init__(self, afetadas=1):
        self.escritas, self.afetadas = [], afetadas

    def cursor(self):
        g = self

        class C:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                pass

            def execute(s, sql, args=None):
                g.escritas.append((sql.split()[0] + ' ' + sql.split()[2], args))
                return g.afetadas

            def executemany(s, sql, lista):
                for a in lista:
                    s.execute(sql, a)
        return C()


PEDIDO = {
    'id': 10, 'pack_id': None, 'status': 'paid', 'total_amount': 53.8, 'buyer': {'id': 7},
    'date_created': '2026-11-30T12:13:41.000-03:00', 'date_last_updated': '2026-11-30T15:17:07.000-03:00',
    'order_items': [{'item': {'id': 'MLB1', 'seller_sku': 'KF-263', 'title': 'Chave'}, 'quantity': 1,
                     'unit_price': 53.8, 'sale_fee': 6.46, 'listing_type_id': 'gold_special', 'stock': {'node_id': 'BRRJ02'}}],
}


def test_gravar_pedido_full_pelo_node_e_datas():
    g = _Gravador()
    assert pedidos.gravar_pedido(g, PEDIDO, '837', None) == 1
    (_, ped), (_, apaga), (_, item) = g.escritas
    assert ped[2] == '2026-11-30 12:13:41' and ped[6] == 'full' and ped[7] == '2026-11-30 18:17:07'
    assert apaga == [10]
    assert item == [10, 1, 'KF-263', 'MLB1', None, 'Chave', 1, 53.8, 6.46, 'gold_special', 'BRRJ02', 1]


def test_gravar_pedido_sem_node_usa_o_envio_e_igual_nao_regrava_itens():
    sem_node = {**PEDIDO, 'order_items': [{**PEDIDO['order_items'][0], 'stock': {}}]}
    g = _Gravador()
    pedidos.gravar_pedido(g, sem_node, '837', 'fulfillment')
    assert g.escritas[0][1][6] == 'full'
    g = _Gravador(afetadas=0)  # nada mudou no ML
    assert pedidos.gravar_pedido(g, sem_node, '837', 'drop_off') == 0 and len(g.escritas) == 1


def test_node_do_proprio_vendedor_nao_e_full():
    p = {**PEDIDO, 'order_items': [{**PEDIDO['order_items'][0], 'stock': {'node_id': 'seller_837_x'}}]}
    g = _Gravador()
    pedidos.gravar_pedido(g, p, '837', None)
    assert g.escritas[0][1][6] == 'normal' and g.escritas[2][1][11] == 0


def test_full_junta_pelo_inventario_e_prefere_o_ativo():
    linhas = {}
    base = {'variacao': None, 'sku': 'A', 'sub_status': None}
    full.juntar(linhas, 'INV1', {**base, 'anuncio': 'MLB1', 'titulo': 'pausado', 'status': 'paused'})
    full.juntar(linhas, 'INV1', {**base, 'anuncio': 'MLB2', 'titulo': 'ativo', 'status': 'active'})
    assert linhas['INV1']['anuncio'] == 'MLB2' and [a['id'] for a in linhas['INV1']['anuncios']] == ['MLB1', 'MLB2']
    assert full.sku_de([{'id': 'SELLER_SKU', 'value_name': 'X'}], 'Y') == 'X' and full.sku_de([], 'Y') == 'Y'


def test_resumo_dos_extintos_ignora_titulo_e_ordem():
    a = [{'id': 'B', 'tipo': None, 'full': 0, 'status': 'active', 'titulo': 'x'}, {'id': 'A', 'tipo': 'gold_pro', 'full': True, 'status': 'paused', 'titulo': 'y'}]
    b = [dict(a[1], titulo='outro'), a[0]]
    assert extintos.resumo(a) == extintos.resumo(b)


def test_cliente_tenta_de_novo_e_faz_ping_em_401(monkeypatch):
    respostas = iter([(401, {}), (429, {}), (200, {'ok': 1})])
    pings = []

    class R:
        def __init__(self, st, js):
            self.status_code, self._js, self.text, self.headers = st, js, '{}', {}

        def json(self):
            return self._js

    c = ml.MLClient()
    monkeypatch.setattr(ml, 'ler_token', lambda nome=None: {'token': 't', 'expira_em': 9e9})
    monkeypatch.setattr(ml, 'ping_token', lambda nome=None: pings.append(1))
    monkeypatch.setattr(ml.time, 'sleep', lambda s: None)
    monkeypatch.setattr(c.session, 'request', lambda *a, **k: R(*next(respostas)))
    assert c.get('/x') == {'ok': 1} and pings == [1] and c.contagem['429'] == 1


def test_post_uma_vez_nao_repete(monkeypatch):
    chamadas = []

    class R:
        status_code, text, headers = 500, 'erro', {}

        def json(self):
            raise ValueError

    c = ml.MLClient()
    monkeypatch.setattr(ml, 'ler_token', lambda nome=None: {'token': 't', 'expira_em': 9e9})
    monkeypatch.setattr(c.session, 'request', lambda *a, **k: chamadas.append(1) or R())
    assert c.post_uma_vez('/nf', {}) == (500, 'erro') and len(chamadas) == 1


def test_atualizar_falha_vira_erro_500(cliente, monkeypatch):
    def falha():
        raise vendas.EmAndamento('Já existe uma atualização em andamento.')
    monkeypatch.setattr(vendas, 'atualizar', falha)
    r = cliente.post('/projecao/api/atualizar')
    assert r.status_code == 500 and r.get_json() == {'error': 'Já existe uma atualização em andamento.'}


@pytest.mark.parametrize('caminho', ['/projecao/'])
def test_pagina(cliente, caminho):
    html = cliente.get(caminho).get_data(as_text=True)
    assert 'href="/projecao/" aria-current="page"' in html and "fetch('/projecao/api/dados')" in html


def test_agenda_tem_a_copia_das_23_55():
    from app import worker
    assert ('vendas', '23:55') in [(n, h) for n, h, _ in worker.AGENDA]
