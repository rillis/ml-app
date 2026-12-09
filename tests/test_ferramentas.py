"""Margem, Simulador e ajustes: API das ferramentas com uma tabela de preços de teste."""
import importlib.util
import json

import pytest
from openpyxl import Workbook

from app.ferramentas import jobs
from app.ferramentas.comum import env, ml
from app.ferramentas.margem import custo


@pytest.fixture()
def tabela(dados):
    pasta = ml.BASE / 'tabelas'
    pasta.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.append(['SKU', 'PRECO'])
    ws.append(['KA-250', 28.52])
    ws.append(['KF-104', 10])
    wb.save(pasta / 'precos.xlsx')
    yield pasta
    (pasta / 'precos.xlsx').unlink()


def test_dados_fora_do_codigo(dados):
    assert ml.BASE == dados / 'ferramentas'
    assert jobs.ESTADO.is_relative_to(dados)


def test_sugerido_crava_a_margem():
    p = custo.sugerido(0, 0.165, 0, 0, 24.24, 0.1845, False)
    recebe = p * (1 - 0.165)
    assert abs((recebe - 24.24) / p - 0.1845) < 0.001


def test_simular(cliente, tabela):
    r = cliente.post('/ferramentas/api/simular', json={'sku': '3xKA-250+KF-104', 'taxa': '16,5', 'frete': '0', 'adc': ''})
    assert r.status_code == 200
    d = r.get_json()
    assert d['custo'] == pytest.approx(3 * 28.52 + 10)
    assert d['custo_desc'] == pytest.approx(d['custo'] * 0.85, abs=0.01)
    assert d['margem'] == pytest.approx(env.margem_meta(), abs=0.001)


def test_simular_valida(cliente, tabela):
    assert cliente.post('/ferramentas/api/simular', json={'sku': ''}).status_code == 400
    r = cliente.post('/ferramentas/api/simular', json={'sku': 'KA-250', 'taxa': 'abc'})
    assert r.status_code == 400 and 'número' in r.get_json()['erro']


def test_config_vai_para_o_config_json(cliente):
    r = cliente.post('/ferramentas/api/config', json={'lucro': '9,5', 'rps': '3'})
    assert r.status_code == 200
    salvo = json.loads(ml.CONFIG.read_text())
    assert salvo['MARGEM_LUCRO'] == '0.095' and salvo['ML_MAX_RPS'] == '3'
    estado = r.get_json()
    assert estado['partes']['lucro'] == pytest.approx(0.095) and estado['rps'] == 3
    assert cliente.post('/ferramentas/api/config', json={'lucro': '50', 'gordura': '30'}).status_code == 400


def test_estado_sem_token_configurado(cliente):
    d = cliente.get('/ferramentas/api/estado').get_json()
    assert d['token']['ok'] is False and d['job'] is None


@pytest.mark.parametrize('corpo, erro', [
    ({'tipo': 'skus'}, 'Tarefa desconhecida'),
    ({'tipo': 'teste', 'ids': 'abc'}, 'MLB'),
    ({'tipo': 'atualizar', 'status': 'x'}, 'Status inválido'),
    ({'tipo': 'clonar'}, 'Escolha os anúncios'),
])
def test_tarefa_invalida(cliente, corpo, erro):
    r = cliente.post('/ferramentas/api/job', json=corpo)
    assert r.status_code == 400 and erro in r.get_json()['erro']


def test_tarefa_sem_token_nao_comeca(cliente):
    r = cliente.post('/ferramentas/api/job', json={'tipo': 'pares'})
    assert r.status_code == 409 and 'Token' in r.get_json()['erro']


@pytest.mark.parametrize('tipo, opcoes', [
    ('atualizar', {'status': 'todos'}), ('recalcular', {}), ('parcial', {'ids': 'MLB1'}),
    ('editar', {'item': 'MLB1', 'preco': 10}), ('pares', {}), ('clonar', {'itens': 'MLB1'}),
    ('formato', {'itens': 'MLB1', 'formato': 'pack', 'qtd': 2}), ('gtin', {'item': 'MLB1'}),
    ('mudanca_baixar', {'status': 'active'}), ('mudanca_aplicar', {'plano': '1'}),
])
def test_tarefas_chamam_modulos_que_existem(tipo, opcoes):
    for _, args in jobs._passos(tipo, opcoes):
        modulo = args()[1]
        assert modulo.startswith('app.ferramentas.')
        assert importlib.util.find_spec(modulo) is not None, modulo


def test_trocar_tabela_so_xlsx(cliente):
    r = cliente.post('/ferramentas/api/tabelas/precos', data={'arquivo': (__import__('io').BytesIO(b'x'), 'a.csv')})
    assert r.status_code == 400


def test_rotas_removidas(cliente):
    assert cliente.get('/ferramentas/api/skus').status_code != 200
    assert cliente.post('/ferramentas/api/envio').status_code != 200


def test_anotacoes_da_mudanca(cliente):
    from app.ferramentas import mudanca
    (mudanca.DADOS / 'anotacoes.json').unlink(missing_ok=True)
    assert cliente.get('/ferramentas/api/mudanca/anotacoes').get_json() == {'texto': '', 'salvo': None}
    r = cliente.put('/ferramentas/api/mudanca/anotacoes', json={'texto': 'ABC-001: só volta em março'})
    assert r.status_code == 200 and r.get_json()['salvo']
    assert cliente.get('/ferramentas/api/mudanca/anotacoes').get_json()['texto'] == 'ABC-001: só volta em março'
    assert cliente.put('/ferramentas/api/mudanca/anotacoes', json={'texto': 1}).status_code == 400
    assert cliente.put('/ferramentas/api/mudanca/anotacoes', json={'texto': 'x' * 100_001}).status_code == 400
    assert cliente.put('/ferramentas/api/mudanca/anotacoes', json={'texto': ''}).status_code == 200
    assert cliente.get('/ferramentas/api/mudanca/anotacoes').get_json()['texto'] == ''
