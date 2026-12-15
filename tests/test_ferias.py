"""Férias: contagem do prazo, rodada completa (com ML e banco falsos), fim das férias e a API."""
import json
from datetime import date, timedelta

import pytest

from app.ferias import rodada, rotas


def test_alvo_conta_regressiva():
    f = {'status': 'ativa', 'inicio': date(2026, 12, 11), 'dias': 10}
    assert rodada.alvo(f, date(2026, 12, 10)) is None
    assert rodada.alvo(f, date(2026, 12, 11)) == 10
    assert rodada.alvo(f, date(2026, 12, 15)) == 6
    assert rodada.alvo(f, date(2026, 12, 20)) == 1
    assert rodada.alvo(f, date(2026, 12, 21)) == 0
    assert rodada.alvo({**f, 'status': 'encerrando'}, date(2026, 12, 12)) == 0


def test_prazo_item():
    termo = lambda **k: {'sale_terms': [{'id': 'MANUFACTURING_TIME', **k}]}  # noqa: E731
    assert rodada.prazo_item(termo(value_struct={'number': 7})) == 7
    assert rodada.prazo_item(termo(value_name='12 dias')) == 12
    assert rodada.prazo_item({'sale_terms': [{'id': 'WARRANTY_TIME', 'value_name': '3 meses'}]}) is None


# ------------------------------------------------------------------ banco e ML falsos

class Banco:
    """Só as consultas que a rodada faz, em memória."""

    def __init__(self, ferias, estoque_volta=300):
        self.ferias, self.estoque_volta = ferias, estoque_volta
        self.rodadas, self.produtos, self.locks = [], {}, []

    def cursor(self):
        b = self

        class C:
            lastrowid = None
            r = []

            def __enter__(s):
                return s

            def __exit__(s, *a):
                pass

            def execute(s, sql, a=None):
                s.r = []
                if 'GET_LOCK' in sql or 'RELEASE_LOCK' in sql:
                    b.locks.append(a[0])
                    s.r = [{'ok': 1}]
                elif sql.startswith('SELECT * FROM ferias WHERE conta = %s AND status IN'):
                    b.locks.append(('atual', a[0]))
                    s.r = [dict(b.ferias)] if b.ferias['status'] in ('agendada', 'ativa', 'encerrando') and a[0] == b.ferias['conta'] else []
                elif sql.startswith('SELECT COUNT(*) AS rodadas'):
                    rs = [r for r in b.rodadas if (r['dia'], r['prazo']) == (a[1], a[2])]
                    s.r = [{'rodadas': len(rs), 'ok': sum(1 for r in rs if r['fim'] and not r['falhas'] and not r['erro'])}]
                elif sql.startswith('UPDATE ferias SET status'):
                    b.ferias['status'] = 'ativa' if "'ativa'" in sql else 'encerrada'
                elif sql.startswith('INSERT INTO ferias_rodadas'):
                    b.rodadas.append({'dia': a[1], 'prazo': a[2], 'fim': None, 'falhas': 0, 'erro': None})
                    s.lastrowid = len(b.rodadas)
                elif sql.startswith('UPDATE ferias_rodadas SET total'):
                    b.rodadas[a[-1] - 1]['falhas'] = a[6]
                elif sql.startswith('UPDATE ferias_rodadas SET fim'):
                    b.rodadas[a[-1] - 1].update(fim=a[0], erro=a[1] if len(a) == 3 else None)
                elif sql.startswith('INSERT INTO ferias_produtos (ferias_id, user_product, tipo'):
                    _, up, tipo, anuncios, titulo, antes, atual_, reposto, _, erro = a
                    p = b.produtos.setdefault(up, {'user_product': up, 'tipo': tipo, 'original': None, 'atual': None,
                                                   'prazos': None, 'estoque_original': antes, 'reposto_em': None})
                    p.update(anuncios=anuncios, titulo=titulo, estoque_atual=atual_, erro=erro)
                    if p['estoque_original'] is None:
                        p['estoque_original'] = antes
                    if reposto:
                        p['reposto_em'] = reposto
                elif sql.startswith('INSERT INTO ferias_produtos'):
                    atual = b.produtos.get(a[1])
                    p = b.produtos.setdefault(a[1], {'user_product': a[1], 'tipo': 'prazo', 'original': a[4],
                                                     'estoque_original': None, 'estoque_atual': None, 'reposto_em': None})
                    p.update(anuncios=a[2], titulo=a[3], atual=a[5], prazos=a[6], erro=a[8], tipo='prazo')
                elif sql.startswith('UPDATE ferias_produtos SET erro'):
                    b.produtos[a[2]]['erro'] = a[0]
                elif sql.startswith('SELECT user_product, anuncios, original, atual, prazos FROM ferias_produtos'):
                    s.r = [{k: p.get(k) for k in ('user_product', 'anuncios', 'original', 'atual', 'prazos')}
                           for p in b.produtos.values()]
                elif sql.startswith('SELECT * FROM ferias_produtos WHERE ferias_id = %s'):
                    s.r = [dict(p) for p in b.produtos.values()]
                elif sql.startswith('SELECT estoque_volta FROM ferias_contas'):
                    s.r = [{'estoque_volta': b.estoque_volta}] if b.estoque_volta else []
                elif sql.startswith('SELECT status, dias FROM ferias'):
                    s.r = [{'status': b.ferias['status'], 'dias': b.ferias['dias']}]
                else:
                    raise AssertionError(sql)

            def fetchone(s):
                return s.r[0] if s.r else None

            def fetchall(s):
                return s.r
        return C()


class ML:
    """Anúncios com prazo e estoque local por produto; PUT muda o prazo ou o estoque (ou falha para os que estão em `recusa`)."""

    uid = 1

    def __init__(self, itens, recusa=(), estoques=None, variacoes=None):
        self.itens, self.recusa, self.puts = itens, set(recusa), []
        self.estoques = estoques or {}  # user product -> estoque local
        self.variacoes = variacoes or {}  # anúncio sem user product -> user products das variações
        self.buscas = []
        self.conflitos, self.copia = {}, None

    def get(self, caminho, params=None):
        if caminho.startswith('/items/'):
            anuncio = caminho.split('/')[2].split('?')[0]
            if anuncio in self.itens:
                return self.itens[anuncio]
            return {'variations': [{'user_product_id': u} for u in self.variacoes.get(anuncio, [])]}
        self.buscas.append(params.get('status'))
        ativos = [k for k, v in self.itens.items() if v.get('status', 'active') == 'active']
        return {'results': ativos if params.get('status') == 'active' else []}

    def get_com_headers(self, caminho):
        up = caminho.split('/')[2]
        return ({'locations': [{'type': 'seller_warehouse', 'store_id': 's', 'network_node_id': 'n',
                                'quantity': self.estoques.get(up, 0)}, {'type': 'meli_facility', 'quantity': 5}]},
                {'X-Version': '7'})

    def get_varios(self, caminhos):
        return {k: dict(self.itens[k], id=k) for k in caminhos}

    def requisitar(self, metodo, caminho, corpo=None, headers=None, **k):
        class R:
            pass
        r = R()
        if caminho.startswith('/user-products/'):
            up = caminho.split('/')[2]
            assert headers == {'x-version': '7'} and corpo['locations'][0]['store_id'] == 's'
            self.puts.append((up, corpo['locations'][0]['quantity']))
            if up in self.recusa:
                r.status_code, r.text, r.json = 400, '', lambda: {'message': 'estoque recusado'}
                return r
            self.estoques[up] = corpo['locations'][0]['quantity']
            r.status_code, r.text = 200, '{}'
            return r
        anuncio = caminho.split('/')[-1]
        valor = corpo['sale_terms'][0]['value_name']
        self.puts.append((anuncio, valor))
        if self.conflitos.get(anuncio):  # 409: o "ML" copia o prazo do irmão no meio da gravação
            self.conflitos[anuncio] -= 1
            if self.copia is not None:
                self.itens[anuncio]['sale_terms'] = [{'id': 'MANUFACTURING_TIME', 'value_struct': {'number': self.copia}}]
            r.status_code, r.text, r.json = 409, '', lambda: {'message': 'conflict'}
            return r
        if anuncio in self.recusa:
            r.status_code, r.text = 400, ''
            r.json = lambda: {'message': 'recusado', 'cause': [{'message': 'item em promoção'}]}
            return r
        prazo = None if valor is None else int(valor.split()[0])
        self.itens[anuncio]['sale_terms'] = [] if prazo is None else [{'id': 'MANUFACTURING_TIME', 'value_struct': {'number': prazo}}]
        r.status_code, r.text = 200, '{}'
        r.json = lambda: self.itens[anuncio]
        return r


def _item(up, prazo=None, full=False, flex=False, status='active'):
    termos = [{'id': 'MANUFACTURING_TIME', 'value_struct': {'number': prazo}}] if prazo else []
    return {'user_product_id': up, 'title': up, 'sale_terms': termos, 'status': status,
            'shipping': {'logistic_type': 'fulfillment' if full else 'drop_off', 'tags': ['self_service_in'] if flex else []}}


@pytest.fixture()
def cenario(monkeypatch):
    monkeypatch.setattr(rodada, 'avisar', lambda *a: None)
    ferias = {'id': 1, 'conta': 'loja', 'status': 'agendada', 'inicio': date(2026, 12, 11), 'dias': 10}
    ml = ML({'MLB1': _item('UP1'), 'MLB2': _item('UP1'), 'MLB3': _item('UP2', prazo=30), 'MLB4': _item('UP3', full=True),
             'MLB5': _item('UP4'), 'MLB6': _item('UP5', full=True), 'MLB7': _item('UP6', status='paused')},
            recusa={'MLB5'}, estoques={'UP1': 300, 'UP2': 300, 'UP3': 300, 'UP4': 300, 'UP5': 97, 'UP6': 0})
    return Banco(ferias), ml


def test_ciclo_completo(cenario):
    banco, ml = cenario
    dia1 = date(2026, 12, 11)
    r = rodada.rodar(ml, banco, 'loja', dia=dia1)
    assert banco.locks[:2] == ['ml_ferias:loja', ('atual', 'loja')]
    assert r == {'ferias': 1, 'conta': 'loja', 'dia': '2026-12-11', 'prazo': 10, 'teste': False, 'total': 5, 'atualizados': 1,
                 'iguais': 1, 'zerados': 2, 'repostos': 0, 'falhas': 1}
    assert banco.ferias['status'] == 'ativa' and set(ml.buscas) == {'active'}  # pausados nem são buscados
    # um PUT por anúncio (MLB1 e MLB2 são do mesmo produto); o prazo 30 não baixa; Full sem prazo e com o
    # estoque local em 0; o pausado fica fora
    assert ml.puts == [('MLB1', '10 dias'), ('MLB2', '10 dias'), ('UP3', 0), ('MLB5', '10 dias'), ('UP5', 0)]
    assert ml.estoques == {'UP1': 300, 'UP2': 300, 'UP3': 0, 'UP4': 300, 'UP5': 0, 'UP6': 0}
    assert banco.produtos['UP5']['tipo'] == 'zerar' and banco.produtos['UP5']['estoque_original'] == 97
    assert 'UP6' not in banco.produtos
    assert banco.produtos['UP2'] == {**banco.produtos['UP2'], 'original': 30, 'atual': 30}
    assert banco.produtos['UP4']['erro'] == 'MLB5: HTTP 400: recusado (item em promoção)' and banco.produtos['UP4']['atual'] is None

    # De novo na mesma hora: já tem rodada com falha, então tenta de novo (até 4 por dia)
    ml.recusa.clear()
    assert rodada.rodar(ml, banco, 'loja', dia=dia1)['atualizados'] == 1
    assert rodada.rodar(ml, banco, 'loja', dia=dia1) == {'pulado': 'Rodada de hoje já feita'}

    # Dia seguinte: prazo 9 (o produto com 30 continua com 30)
    r = rodada.rodar(ml, banco, 'loja', dia=dia1 + timedelta(days=1))
    assert r['prazo'] == 9 and r['atualizados'] == 2 and banco.produtos['UP2']['atual'] == 30

    # Full zerado sem estoque Full fica pausado por falta de estoque (some da busca de ativos), mas recebe o estoque da volta
    ml.itens['MLB6']['status'] = 'paused'
    # Volta: tira o prazo, todos recebem o estoque da volta (300) e encerra; um estoque recusado tenta de novo
    ml.recusa.add('UP2')
    ml.estoques['UP2'] = 10
    volta = dia1 + timedelta(days=10)
    ml.puts.clear()
    r = rodada.rodar(ml, banco, 'loja', dia=volta)
    assert r['prazo'] == 0 and r['atualizados'] == 2 and r['repostos'] == 4 and r['falhas'] == 1 and r['estoque_volta'] == 300
    assert ml.puts[:3] == [('MLB1', None), ('MLB2', None), ('MLB5', None)]
    assert ml.estoques == {'UP1': 300, 'UP2': 10, 'UP3': 300, 'UP4': 300, 'UP5': 300, 'UP6': 0}  # o pausado UP6 fica fora
    assert banco.ferias['status'] == 'ativa' and banco.produtos['UP2']['erro'] == 'HTTP 400: estoque recusado'
    ml.recusa.clear()
    ml.estoques['UP1'] = 299  # vendeu depois de reposto: não repõe de novo
    ml.puts.clear()
    r = rodada.rodar(ml, banco, 'loja', dia=volta)
    assert ml.puts == [('UP2', 300)] and r['repostos'] == 1 and r['falhas'] == 0 and ml.estoques['UP1'] == 299
    assert banco.ferias['status'] == 'encerrada'


def test_volta_sem_estoque_definido_falha(cenario):
    banco, ml = cenario
    banco.ferias.update(status='encerrando')
    banco.estoque_volta = None
    with pytest.raises(RuntimeError, match='estoque da volta'):
        rodada.rodar(ml, banco, 'loja', dia=date(2026, 12, 12))
    assert ml.puts == []


def test_antes_do_inicio_e_sem_ferias(cenario):
    banco, ml = cenario
    assert rodada.rodar(ml, banco, 'loja', dia=date(2026, 12, 1)) == {'pulado': 'Férias agendadas para 2026-12-11'}
    assert rodada.rodar(ml, banco, 'outra', dia=date(2026, 12, 11)) == {'pulado': 'Sem férias em andamento'}
    banco.ferias['status'] = 'cancelada'
    assert rodada.rodar(ml, banco, 'loja') == {'pulado': 'Sem férias em andamento'}
    assert ml.puts == []


def test_teste_com_so_nao_grava_rodada(cenario):
    banco, ml = cenario
    r = rodada.rodar(ml, banco, 'loja', so=['MLB3'], dia=date(2026, 12, 11))
    assert r['teste'] is True and banco.rodadas == [] and banco.ferias['status'] == 'agendada'


def test_interrompida_pela_tela(cenario, monkeypatch):
    banco, ml = cenario
    ml.itens.update({f'MLX{i}': _item(f'UPX{i}') for i in range(12)})
    original = ML.requisitar

    def muda_no_meio(self, *a, **k):
        banco.ferias['dias'] = 5  # alguém mudou o dia final pela tela
        return original(self, *a, **k)
    monkeypatch.setattr(ML, 'requisitar', muda_no_meio)
    r = rodada.rodar(ml, banco, 'loja', dia=date(2026, 12, 11))
    assert r['interrompida'] is True and banco.rodadas[-1]['erro'].startswith('Interrompida')


# ------------------------------------------------------------------ API

@pytest.fixture()
def api(cliente, monkeypatch):
    disparos = []
    monkeypatch.setattr(rotas, 'disparar_rodada', lambda conta: disparos.append(conta))
    monkeypatch.setattr(rodada, 'hoje', lambda: date(2026, 12, 1))
    monkeypatch.setattr(rotas.ml, 'token_padrao', lambda: 'loja')
    monkeypatch.setattr(rotas.contas, 'listar', lambda: ([{'conta': 'loja', 'rotulo': 'LOJA', 'invalido': False},
                                                          {'conta': 'mae', 'rotulo': 'MAE', 'invalido': False},
                                                          {'conta': 'velha', 'rotulo': 'VELHA', 'invalido': True}], None))
    return cliente, disparos


def _con_com(monkeypatch, atual, estoque_volta=300):
    """atual: {conta: férias em andamento}."""
    gravado = []

    class Con:
        def cursor(self):
            class C:
                def __enter__(s):
                    return s

                def __exit__(s, *a):
                    pass

                def execute(s, sql, a=None):
                    gravado.append((sql, a))

                def fetchone(s):
                    return {'estoque_volta': estoque_volta} if estoque_volta else None
            return C()

    class Abre:
        def __enter__(self):
            return Con()

        def __exit__(self, *a):
            pass
    monkeypatch.setattr(rotas.db, 'transacao', lambda banco: Abre())
    monkeypatch.setattr(rotas.db, 'consultar', lambda con, sql, a=None: [])
    monkeypatch.setattr(rodada, 'atual', lambda con, conta: atual.get(conta))
    return gravado


def test_ativar_valida_e_dispara_so_quando_comeca_hoje(api, monkeypatch):
    cliente, disparos = api
    gravado = _con_com(monkeypatch, {'loja': {'id': 1, 'status': 'ativa', 'inicio': date(2026, 12, 1), 'dias': 5}})
    # A conta padrão já está de férias; a da mãe é independente
    r = cliente.post('/ferias/api/ativar', data={'inicio': '2026-12-01', 'fim': '2026-12-05'})
    assert r.status_code == 409 and disparos == []
    r = cliente.post('/ferias/api/ativar', data={'conta': 'mae', 'inicio': '2026-12-01', 'fim': '2026-12-05'})
    assert r.get_json() == {'ok': True, 'rodando': True} and disparos == ['mae']
    insert = [g for g in gravado if g[0].startswith('INSERT INTO ferias ')][0]
    assert insert[1][:3] == ['mae', date(2026, 12, 1), 5]
    assert cliente.post('/ferias/api/ativar', data={'conta': 'velha', 'inicio': '2026-12-01', 'fim': '2026-12-05'}).status_code == 409
    assert cliente.post('/ferias/api/ativar', data={'conta': 'sumiu', 'inicio': '2026-12-01', 'fim': '2026-12-05'}).status_code == 404
    r = cliente.post('/ferias/api/ativar', data={'conta': 'mae', 'inicio': '2026-12-10', 'fim': '2027-03-01'})
    assert r.status_code == 400 and 'No máximo 60 dias' in r.get_json()['error']
    assert cliente.post('/ferias/api/ativar', data={'conta': 'mae', 'inicio': '2026-11-01', 'fim': '2026-11-02'}).status_code == 400


def test_encerrar_agendada_cancela_sem_rodar(api, monkeypatch):
    cliente, disparos = api
    gravado = _con_com(monkeypatch, {'loja': {'id': 1, 'status': 'agendada', 'inicio': date(2026, 12, 11), 'dias': 25}})
    assert cliente.post('/ferias/api/encerrar', data={'conta': 'mae'}).status_code == 409  # a da mãe não tem férias
    assert cliente.post('/ferias/api/encerrar').get_json() == {'ok': True, 'rodando': False}
    assert disparos == [] and "status = 'cancelada'" in gravado[0][0]
    assert cliente.post('/ferias/api/rodar').status_code == 409
    assert cliente.post('/ferias/api/sumir').status_code == 400


def test_agenda_de_hora_em_hora(monkeypatch):
    from datetime import datetime

    from app import worker
    estado = {}
    monkeypatch.setattr(worker, '_ler_agenda', lambda: dict(estado))
    monkeypatch.setattr(worker, '_gravar_agenda', lambda e: estado.update(e))
    threads = []
    monkeypatch.setattr(worker.threading, 'Thread', lambda **k: type('T', (), {'start': lambda s: threads.append(k)})())
    h = datetime(2026, 12, 11, 10, 4, tzinfo=rodada.FUSO)
    assert worker.rodar_ferias_da_hora(h) is False
    assert worker.rodar_ferias_da_hora(h.replace(minute=5)) is True
    assert worker.rodar_ferias_da_hora(h.replace(minute=40)) is False
    assert worker.rodar_ferias_da_hora(h.replace(hour=11, minute=7)) is True

    # Cada conta com férias roda na sua thread, com o seu token
    monkeypatch.setattr(worker.ferias, 'contas_em_andamento', lambda: ['loja', 'mae'])
    threads.clear()
    worker._ferias_todas()
    assert [t['args'] for t in threads] == [('loja',), ('mae',)]


def test_pagina(cliente):
    html = cliente.get('/ferias/').get_data(as_text=True)
    assert "fetch('/ferias/api/estado'" in html and 'id="contas"' in html and 'href="/ferias/" aria-current="page"' in html


def test_estoque_da_volta(api, monkeypatch):
    cliente, disparos = api
    gravado = _con_com(monkeypatch, {}, estoque_volta=None)
    r = cliente.post('/ferias/api/ativar', data={'conta': 'mae', 'inicio': '2026-12-01', 'fim': '2026-12-05'})
    assert r.status_code == 400 and 'estoque da volta' in r.get_json()['error']
    assert cliente.post('/ferias/api/estoque', data={'conta': 'mae', 'estoque': '0'}).status_code == 400
    assert cliente.post('/ferias/api/estoque', data={'conta': 'mae', 'estoque': 'abc'}).status_code == 400
    r = cliente.post('/ferias/api/estoque', data={'conta': 'mae', 'estoque': '99'})
    assert r.get_json() == {'ok': True, 'rodando': False} and disparos == []
    assert gravado[-1][0].startswith('INSERT INTO ferias_contas') and gravado[-1][1][:2] == ['mae', 99]


def test_user_product_com_prefixo_mlbu_nao_e_modelo_antigo():
    ml = ML({}, estoques={'MLBU0000000001': 50})
    assert rodada.gravar_estoque(ml, 'MLBU0000000001', 0) == (50, None)
    assert ml.puts == [('MLBU0000000001', 0)]
    assert rodada.gravar_estoque(ml, 'MLB0000000001', 0)[1].startswith('Anúncio sem user product')


def test_flex_recebe_prazo_e_nao_zera(monkeypatch):
    monkeypatch.setattr(rodada, 'avisar', lambda *a: None)
    banco = Banco({'id': 1, 'conta': 'loja', 'status': 'agendada', 'inicio': date(2026, 12, 11), 'dias': 10})
    ml = ML({'MLB1': _item('UP1', flex=True), 'MLB2': _item('UP2', full=True, flex=True)}, estoques={'UP1': 99, 'UP2': 99})
    banco.produtos['UP1'] = {'user_product': 'UP1', 'tipo': 'zerar', 'anuncios': '["MLB1"]', 'titulo': 'UP1', 'original': None, 'atual': None, 'prazos': None,
                             'estoque_original': 99, 'estoque_atual': 0, 'reposto_em': None}
    r = rodada.rodar(ml, banco, 'loja', dia=date(2026, 12, 11))
    assert ml.puts == [('MLB1', '10 dias'), ('UP2', 0)] and r['atualizados'] == 1 and r['zerados'] == 1
    assert ml.estoques == {'UP1': 99, 'UP2': 0}  # só o Full zera
    assert banco.produtos['UP1']['tipo'] == 'prazo'  # quem foi zerado como Flex passa a ser de prazo (a volta tira)


def test_conflito_409_rele_e_tenta_de_novo(monkeypatch):
    monkeypatch.setattr(rodada, 'ESPERA_CONFLITO', 0)
    ml = ML({'MLB1': _item('UP1', prazo=24), 'MLB2': _item('UP1', prazo=24), 'MLB3': _item('UP1', prazo=24)})
    ml.conflitos, ml.copia = {'MLB1': 1}, 23
    assert rodada.gravar_prazo(ml, 'MLB1', 23) is None  # o irmão já passou o 23: conta como certo, sem 2º PUT
    assert ml.puts == [('MLB1', '23 dias')]
    ml.conflitos, ml.copia = {'MLB2': 1}, None
    assert rodada.gravar_prazo(ml, 'MLB2', 23) is None  # ainda com 24: grava de novo
    assert ml.puts[1:] == [('MLB2', '23 dias'), ('MLB2', '23 dias')] and rodada.prazo_item(ml.itens['MLB2']) == 23
    ml.conflitos = {'MLB3': 2}
    assert rodada.gravar_prazo(ml, 'MLB3', 23).startswith('HTTP 409')  # dois 409 seguidos: fica para a próxima rodada


def test_anuncio_com_variacoes_usa_o_user_product_de_cada_uma():
    ml = ML({}, estoques={'MLBU1': 0, 'MLBU2': 0, 'MLBU3': 5}, recusa={'MLBU3'},
            variacoes={'MLB0000000001': ['MLBU1', 'MLBU2'], 'MLB0000000002': ['MLBU1', 'MLBU3'],
                       'MLB0000000003': ['MLBU1', None]})
    assert rodada.gravar_estoque(ml, 'MLB0000000001', 0) == (0, None)  # todas já em 0: nada gravado
    assert ml.puts == []
    assert rodada.gravar_estoque(ml, 'MLB0000000001', 99) == (0, None)
    assert ml.puts == [('MLBU1', 99), ('MLBU2', 99)]
    assert rodada.gravar_estoque(ml, 'MLB0000000001', 99) == (99, None)  # já certas: conta como "já estavam certos"
    antes, erro = rodada.gravar_estoque(ml, 'MLB0000000002', 0)
    assert antes == 104 and erro == 'MLBU3: HTTP 400: estoque recusado'
    assert rodada.gravar_estoque(ml, 'MLB0000000003', 0)[1].startswith('Anúncio sem user product')


def test_aviso_separa_prazo_e_estoque(monkeypatch):
    from collections import Counter
    enviados = []
    monkeypatch.setattr(rodada.config, 'FERIAS_DISCORD_WEBHOOK', 'x')
    monkeypatch.setattr(rodada.config, 'FERIAS_DISCORD_MENCAO', '')
    monkeypatch.setattr(rodada.config, 'PAINEL_URL', '')
    monkeypatch.setattr(rodada.contas, 'rotulo', lambda c: 'LOJA')
    monkeypatch.setattr(rodada.discord, 'enviar', lambda w, js: enviados.append(js['embeds'][0]))
    f = {'conta': 'loja', 'inicio': date(2026, 12, 11), 'dias': 10}
    r = {'atualizados': 5, 'iguais': 1, 'zerados': 2, 'repostos': 0, 'falhas': 3}
    rodada.avisar(f, date(2026, 12, 11), 10, r, None, {'prazo': Counter(), 'estoque': Counter({'HTTP 400: x': 3}),
                                                       'estoque_iguais': 1})
    e = enviados[0]
    assert e['title'].endswith('com falhas')
    assert '✅ **Prazo de 10 dias' in e['description'] and 'atualizados: 5 · já estavam certos: 1 · falhas: 0' in e['description']
    assert '⚠️ **Estoque local em 0' in e['description'] and 'zerados: 1 · já estavam em 0: 1 · falhas: 3\n↳ 3× HTTP 400: x' in e['description']


def test_prazo_em_todos_os_anuncios_do_produto(cenario):
    banco, ml = cenario
    dia1 = date(2026, 12, 11)
    ml.itens['MLB2']['sale_terms'] = [{'id': 'MANUFACTURING_TIME', 'value_struct': {'number': 15}}]
    ml.recusa.add('MLB2')
    r = rodada.rodar(ml, banco, 'loja', dia=dia1)
    # MLB2 tem prazo 15 (maior que o do dia) e já estava certo; MLB1 foi gravado; o produto não conta como falha
    assert r['falhas'] == 1 and ('MLB2', '15 dias') not in ml.puts
    assert json.loads(banco.produtos['UP1']['prazos']) == {'MLB1': [None, 10], 'MLB2': [15, 15]}
    ml.itens['MLB2']['sale_terms'] = []  # alguém tirou o prazo do MLB2: a rodada volta a pôr 15, e falha
    ml.recusa = {'MLB2'}
    r = rodada.rodar(ml, banco, 'loja', dia=dia1)
    assert r['falhas'] == 1 and banco.produtos['UP1']['erro'] == 'MLB2: HTTP 400: recusado (item em promoção)'
    assert json.loads(banco.produtos['UP1']['prazos'])['MLB2'] == [15, None]


def test_rodada_antiga_so_com_o_primeiro_anuncio(cenario):
    banco, ml = cenario
    dia1 = date(2026, 12, 11)
    banco.ferias['status'] = 'ativa'
    # Rodada de antes da correção: só o MLB1 recebeu o prazo e não havia prazos por anúncio
    ml.itens['MLB1']['sale_terms'] = [{'id': 'MANUFACTURING_TIME', 'value_struct': {'number': 10}}]
    banco.produtos['UP1'] = {'user_product': 'UP1', 'tipo': 'prazo', 'anuncios': '["MLB1", "MLB2"]', 'titulo': 'UP1',
                             'original': None, 'atual': 10, 'prazos': None, 'estoque_original': None,
                             'estoque_atual': None, 'reposto_em': None, 'erro': None}
    rodada.rodar(ml, banco, 'loja', dia=dia1)
    assert ('MLB2', '10 dias') in ml.puts and ('MLB1', '10 dias') not in ml.puts
    assert json.loads(banco.produtos['UP1']['prazos']) == {'MLB1': [None, 10], 'MLB2': [None, 10]}


def test_anuncio_que_ja_recebeu_o_prazo_do_irmao_herda_o_de_antes(cenario):
    banco, ml = cenario
    banco.ferias['status'] = 'ativa'
    # O ML já copiou o prazo das férias para o MLB2: o de antes dele é o do irmão (sem prazo), não 10
    for k in ('MLB1', 'MLB2'):
        ml.itens[k]['sale_terms'] = [{'id': 'MANUFACTURING_TIME', 'value_struct': {'number': 10}}]
    banco.produtos['UP1'] = {'user_product': 'UP1', 'tipo': 'prazo', 'anuncios': '["MLB1", "MLB2"]', 'titulo': 'UP1',
                             'original': None, 'atual': 10, 'prazos': None, 'estoque_original': None,
                             'estoque_atual': None, 'reposto_em': None, 'erro': None}
    rodada.rodar(ml, banco, 'loja', dia=date(2026, 12, 11))
    assert json.loads(banco.produtos['UP1']['prazos']) == {'MLB1': [None, 10], 'MLB2': [None, 10]}
    banco.ferias['status'] = 'encerrando'
    ml.puts.clear()
    rodada.rodar(ml, banco, 'loja', dia=date(2026, 12, 12))
    assert ('MLB1', None) in ml.puts and ('MLB2', None) in ml.puts  # a volta tira o prazo dos dois


def test_aviso_conta_estoque_que_ja_estava_certo(cenario, monkeypatch):
    banco, ml = cenario
    avisos = []
    monkeypatch.setattr(rodada, 'avisar', lambda *a: avisos.append(a))
    ml.estoques['UP5'] = 0  # o Full já estava sem estoque local: nada é gravado nele
    rodada.rodar(ml, banco, 'loja', dia=date(2026, 12, 11))
    assert ('UP5', 0) not in ml.puts and avisos[-1][5]['estoque_iguais'] == 1 and avisos[-1][3]['zerados'] == 2
