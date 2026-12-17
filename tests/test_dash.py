"""Dash: textos dos eventos, regras do expediente, ordem das reclamações, HTML da fila, logs e a API."""
from datetime import datetime

from app.dash import banco, ml, rotas, sistema


def test_itens_texto():
    assert banco.itens_texto("['1x ABC-001', '2x ABC-002']") == '1x ABC-001 + 2x ABC-002'
    assert banco.itens_texto('[1x ABC]') == '1x ABC'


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


def test_expediente():
    con = _Con({'feriados': []})
    assert banco.expediente(con, datetime(2026, 12, 1, 17, 59, tzinfo=banco.FUSO)) is True
    assert banco.expediente(con, datetime(2026, 12, 1, 18, 0, tzinfo=banco.FUSO)) is False
    assert banco.expediente(con, datetime(2026, 12, 5, 10, 0, tzinfo=banco.FUSO)) is False  # sábado
    assert banco.expediente(_Con({'feriados': [{'f': 1}]}), datetime(2026, 12, 1, 10, tzinfo=banco.FUSO)) is False


def test_eventos_formatados():
    con = _Con({
        'post_purchase\n        WHERE type LIKE': [{'order_id': '22'}],
        'UNION ALL': [
            {'fonte': 'venda', 'id': 1, 'post_time': datetime(2026, 11, 30, 11, 26), 'res_id': '/orders/22', 'sub': 'venda_full',
             'a': "['1x ABC-001']", 'b': 146.72, 'c': None},
            {'fonte': 'reclamacao', 'id': 2, 'post_time': datetime(2026, 11, 30, 11, 32), 'res_id': '/claims/9', 'sub': None,
             'a': '22', 'b': 'Cancelamento da compra por parte do comprador.', 'c': 'Desistiu'},
        ]})
    v, r = banco.eventos(con)
    assert v['quando'] == '2026-11-30T11:26:00-03:00' and v['titulo'] == '1x ABC-001' and v['cancelado'] is True
    assert r['titulo'] == 'Cancelada pelo comprador · Desistiu'


def test_ordem_das_reclamacoes():
    class ML:
        uid = 1

        def get(self, caminho, params=None):
            if caminho.startswith('/post-purchase/v1/claims/search'):
                return {'data': [
                    {'id': 1, 'date_created': '2026-11-01', 'players': []},
                    {'id': 2, 'date_created': '2026-11-02', 'players': [{'user_id': 1, 'available_actions': [{'action': 'refund', 'due_date': '2026-12-05'}]}]},
                    {'id': 3, 'date_created': '2026-11-03', 'players': [{'user_id': 1, 'available_actions': [{'action': 'refund', 'due_date': '2026-12-02'}]}]},
                    {'id': 4, 'date_created': '2026-11-04', 'players': []},
                ]}
            raise AssertionError(caminho)
    r = ml.reclamacoes(ML(), {}, {})
    assert [c['id'] for c in r['lista']] == [3, 2, 4, 1] and r['acao'] == 2
    assert r['lista'][0]['acoes'] == ['Devolver o dinheiro']


def test_mediacao_so_com_mensagem_nao_precisa_de_acao():
    class ML:
        uid = 1

        def get(self, caminho, params=None):
            if caminho.startswith('/post-purchase/v1/claims/search'):
                return {'data': [
                    {'id': 1, 'stage': 'dispute', 'players': [{'user_id': 1, 'available_actions': [
                        {'action': 'send_message_to_mediator', 'mandatory': False, 'due_date': None}]}]},
                    {'id': 2, 'stage': 'dispute', 'players': [{'user_id': 1, 'available_actions': [
                        {'action': 'send_message_to_mediator', 'mandatory': False, 'due_date': None},
                        {'action': 'refund', 'mandatory': False, 'due_date': None}]}]},
                    # Revisar devolução: no Full é o ML que revisa; fora do Full é do vendedor
                    {'id': 3, 'stage': 'dispute', 'fulfilled': True, 'players': [{'user_id': 1, 'available_actions': [
                        {'action': 'return_review_ok', 'mandatory': False, 'due_date': None},
                        {'action': 'return_review_fail', 'mandatory': False, 'due_date': None}]}]},
                    {'id': 4, 'stage': 'dispute', 'fulfilled': False, 'players': [{'user_id': 1, 'available_actions': [
                        {'action': 'return_review_ok', 'mandatory': False, 'due_date': None}]}]},
                ]}
            raise AssertionError(caminho)
    r = ml.reclamacoes(ML(), {}, {})
    precisa = {c['id']: c['precisa'] for c in r['lista']}
    assert precisa == {1: False, 2: True, 3: False, 4: True} and r['acao'] == 2


def test_html_da_fila_escapa_e_linka():
    jobs = [{'id': 7, 'handler': 'orders_v2', 'dedup_key': '/orders/123', 'status': 'failed', 'attempts': 5,
             'next_attempt_at': None, 'updated_at': datetime(2026, 11, 30, 10, 0, 1), 'last_error': '<b>x</b>'}]
    html = sistema.html_atencao(jobs)
    assert 'https://www.mercadolivre.com.br/vendas/123/detalhe' in html and '&lt;b&gt;x&lt;/b&gt;' in html
    assert 'em 30/11 10:00:01' in html and '>Reprocessar<' in html
    assert 'Nada precisando' in sistema.html_atencao([])


def test_logs_com_cores():
    assert sistema.ansi_html('\x1b[32mok\x1b[0m <x>') == '<span class="text-green-400">ok</span> &lt;x&gt;'


def test_api_valida(cliente):
    assert cliente.get('/dash/api/nada').status_code == 404
    assert cliente.get('/dash/api/reprocessar').status_code == 405
    r = cliente.post('/dash/api/responder', json={'pergunta': 1, 'texto': ' '})
    assert r.status_code == 400 and r.get_json() == {'erro': 'Escreva uma resposta de até 2000 caracteres.'}
    assert cliente.post('/dash/api/descartar', json={}).get_json() == {'erro': 'Informe o id.'}


def test_pagina(cliente):
    html = cliente.get('/dash/').get_data(as_text=True)
    assert 'lg:h-screen' in html and '/assets/js/dash.js' in html and 'href="/dash/" aria-current="page"' in html


def test_ferias_conta_vendas_aguardando_prazo(monkeypatch):
    from contextlib import contextmanager
    from datetime import timedelta
    from app import db, ml as app_ml
    from app.ferias import contas, rodada

    @contextmanager
    def conectar(banco):
        yield None
    hoje = rodada.hoje()
    monkeypatch.setattr(db, 'conectar', conectar)
    monkeypatch.setattr(app_ml, 'token_padrao', lambda: 'conta-a')
    monkeypatch.setattr(contas, 'rotulo', lambda c: 'LOJA')
    f = {'id': 7, 'status': 'ativa', 'inicio': hoje - timedelta(days=2), 'dias': 10, 'conta': 'conta-a'}
    monkeypatch.setattr(rodada, 'atual', lambda con, conta: f)
    futuro = (hoje + timedelta(days=9)).isoformat() + 'T10:00:00.000-03:00'
    depois = (hoje + timedelta(days=10)).isoformat() + 'T10:00:00.000-03:00'

    class ML:
        uid = 1
        chamadas = 0

        def get(self, caminho, params=None):
            ML.chamadas += 1
            assert caminho == '/orders/search'
            return {'paging': {'total': 4}, 'results': [
                {'id': 1, 'manufacturing_ending_date': futuro},
                {'id': 2, 'pack_id': 9, 'manufacturing_ending_date': depois},
                {'id': 3, 'pack_id': 9, 'manufacturing_ending_date': depois},  # mesmo pacote: uma venda
                {'id': 4, 'manufacturing_ending_date': '2020-01-01T10:00:00.000-03:00'},  # prazo já passou
                {'id': 5},  # sem prazo (Full)
            ]}
    mem = {}
    r = ml.ferias(ML(), mem)
    assert r['ativa'] and r['conta'] == 'LOJA' and r['aguardando'] == 2 and r['prazo_hoje'] == 8
    assert r['proxima'] == futuro and r['ultima'] == depois
    assert r['fim'] == (hoje + timedelta(days=7)).isoformat() and r['volta'] == (hoje + timedelta(days=8)).isoformat()
    ml.ferias(ML(), mem)
    assert ML.chamadas == 1  # a contagem fica guardada por um tempo

    monkeypatch.setattr(rodada, 'atual', lambda con, conta: {**f, 'status': 'agendada'})
    assert ml.ferias(ML(), mem) == {'ativa': False} and mem == {}
