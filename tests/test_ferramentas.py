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


def _consulta(tabela_faixas):
    """consulta(k) que anota as faixas perguntadas."""
    pedidas = []

    def f(k):
        pedidas.append(k)
        return tabela_faixas[k]
    return f, pedidas


def test_sugerido_faixas_fica_no_degrau_quando_nenhuma_faixa_crava():
    # abaixo de R$ 150: tarifa 17% e envio 19,05 (pede 153,18); a partir de R$ 150: 14% e 21,35 (pede 149,78)
    k150 = custo.faixa(150)
    consulta, pedidas = _consulta({k150 - 1: (0.17, 19.05)})
    p, taxa, envio, piso = custo.sugerido_faixas(153.18, 0.14, 21.35, 79.75, 0.185, consulta)
    assert (p, taxa, envio, piso) == (150, 0.14, 21.35, 150)
    assert pedidas == [k150 - 1]


def test_sugerido_faixas_desce_de_faixa_quando_da():
    # R$ 79 a 99,99: envio 13,85 (sugerido 85,02); abaixo de R$ 79 o envio cai para 8,25
    consulta, _ = _consulta({custo.faixa(78): (0.12, 8.25)})
    p, taxa, envio, piso = custo.sugerido_faixas(85.02, 0.12, 13.85, 45.24, 0.185, consulta)
    assert (p, envio, piso) == (76.96, 8.25, 0)
    assert (p * (1 - taxa) - envio - 45.24) / p == pytest.approx(0.185, abs=0.0005)


def test_sugerido_faixas_sobe_quando_a_conta_cai_em_outra_faixa():
    # preço atual na faixa de R$ 100; a conta pede 127,86, onde o envio é 19,05
    consulta, _ = _consulta({custo.faixa(120): (0.17, 19.05)})
    p, _, envio, _ = custo.sugerido_faixas(113.71, 0.17, 16.85, 65.62, 0.185, consulta)
    assert (p, envio) == (131.27, 19.05)


def test_sugerido_faixas_longe_do_degrau_nao_pergunta():
    consulta, pedidas = _consulta({})
    assert custo.sugerido_faixas(187, 0.14, 21.35, 105, 0.185, consulta)[0] == custo.sugerido(0, 0.14, 0, 21.35, 105, 0.185, False)
    assert pedidas == []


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


def test_mudanca_baixar_passa_a_conta():
    args = jobs._passos('mudanca_baixar', {'status': 'active', 'conta': 'conta-b'})[0][1]()
    assert args[args.index('--conta') + 1] == 'conta-b'


def test_mudanca_baixar_conta_fora_do_ml_tokens(cliente):
    r = cliente.post('/ferramentas/api/job', json={'tipo': 'mudanca_baixar', 'conta': 'conta-b', 'status': ['active'],
                                                   'tipos': ['gold_pro'], 'envios': ['full'], 'colunas': ['preco']})
    assert r.status_code == 400 and 'conta-b' in r.get_json()['erro']


def test_mudanca_plano_leva_a_conta_do_download(cliente):
    from app.ferramentas import mudanca
    from app.ferramentas.mudanca import baixar, comparar
    anuncios = {'MLB0000000001': {'codigo': 'MLB0000000001', 'up': 'MLBU1', 'sku': 'ABC-001', 'titulo': 'Teste', 'tipo': 'Premium',
                                  'full': False, 'status': 'active', 'preco': 10.0, 'catalogo': False, 'tem_up': True}}
    produtos = {'MLBU1': {'up': 'MLBU1', 'anuncios': ['MLB0000000001'], 'titulo': 'Teste', 'full': False, 'estoque_full': 0,
                          'sku': 'ABC-001', 'estoque_local': 5, 'prazo': None, 'tem_up': True}}
    arq = mudanca.DADOS / 'teste-conta.xlsx'
    arq.parent.mkdir(parents=True, exist_ok=True)
    baixar.planilha('1', anuncios, produtos, 'teste', arq, mudanca.OPCIONAIS, 'conta-b', 'LOJA B')
    mudanca.gravar_json(mudanca.DADOS / 'retrato-1.json', {'id': '1', 'gerado': 'x', 'filtros': 'teste', 'planilha': arq.name,
                                                          'conta': 'conta-b', 'conta_rotulo': 'LOJA B', 'user_id': 123,
                                                          'anuncios': anuncios, 'produtos': produtos})
    from openpyxl import load_workbook
    wb = load_workbook(arq)
    assert wb['Leia-me']['B2'].value == 'conta-b'
    wb['Anúncios']['H2'] = 12  # preço
    wb.save(arq)
    plano = comparar.comparar(arq)
    assert (plano['conta'], plano['conta_rotulo'], plano['user_id']) == ('conta-b', 'LOJA B', 123)
    assert [m['campo'] for m in plano['mudancas']] == ['preco']
    assert mudanca.conta_de({}) == ''  # sem conta no retrato (antigo): o token padrão, vazio nos testes
    arq.unlink()
