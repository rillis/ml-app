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
    wa = wb['Anúncios']
    wa.cell(row=2, column=next(c.column for c in wa[1] if c.value == 'Preço'), value=12)
    wb.save(arq)
    plano = comparar.comparar(arq)
    assert (plano['conta'], plano['conta_rotulo'], plano['user_id']) == ('conta-b', 'LOJA B', 123)
    assert [m['campo'] for m in plano['mudancas']] == ['preco']
    assert mudanca.conta_de({}) == ''  # sem conta no retrato (antigo): o token padrão, vazio nos testes
    arq.unlink()


def test_mudanca_planilha_livre_ignora_o_que_nao_e_editavel(cliente):
    from openpyxl import load_workbook
    from app.ferramentas import mudanca
    from app.ferramentas.mudanca import baixar, comparar
    anuncio = {'up': '', 'sku': '', 'titulo': 'Teste', 'tipo': 'Premium', 'full': False, 'status': 'active', 'preco': 10.0,
               'catalogo': False, 'tem_up': True}
    anuncios = {'MLB0000000001': {**anuncio, 'codigo': 'MLB0000000001', 'up': 'MLBU1', 'sku': 'ABC-001'},
                'MLB0000000002': {**anuncio, 'codigo': 'MLB0000000002', 'up': 'MLBU2', 'sku': 'ABC-002', 'full': True},
                'MLB0000000003': {**anuncio, 'codigo': 'MLB0000000003', 'up': 'MLBU3', 'sku': 'ABC-003', 'status': 'under_review'},
                'MLB0000000004': {**anuncio, 'codigo': 'MLB0000000004', 'up': 'MLBU4', 'sku': 'ABC-004', 'status': 'under_review'}}
    produto = {'titulo': 'Teste', 'full': False, 'estoque_full': 0, 'estoque_local': 5, 'prazo': None, 'tem_up': True}
    produtos = {'MLBU1': {**produto, 'up': 'MLBU1', 'anuncios': ['MLB0000000001'], 'sku': 'ABC-001'},
                'MLBU2': {**produto, 'up': 'MLBU2', 'anuncios': ['MLB0000000002'], 'sku': 'ABC-002', 'full': True, 'estoque_full': 3},
                'MLBU3': {**produto, 'up': 'MLBU3', 'anuncios': ['MLB0000000003'], 'sku': 'ABC-003'},
                'MLBU4': {**produto, 'up': 'MLBU4', 'anuncios': ['MLB0000000004'], 'sku': 'ABC-004'}}
    arq = mudanca.DADOS / 'teste-livre.xlsx'
    arq.parent.mkdir(parents=True, exist_ok=True)
    baixar.planilha('2', anuncios, produtos, 'teste', arq, mudanca.OPCIONAIS, 'conta-b', 'LOJA B')
    mudanca.gravar_json(mudanca.DADOS / 'retrato-2.json', {'id': '2', 'gerado': 'x', 'filtros': 'teste', 'planilha': arq.name,
                                                          'conta': 'conta-b', 'anuncios': anuncios, 'produtos': produtos})
    wb = load_workbook(arq)
    wa, wp = wb['Anúncios'], wb['Produtos']
    assert not wa.protection.sheet and not wp.protection.sheet and not wb['Leia-me'].protection.sheet
    linha = {wa.cell(row=n, column=1).value: n for n in range(2, wa.max_row + 1)}
    col = {c.value: c.column for c in wa[1]}
    wa.cell(row=1, column=20, value='Margem')  # coluna nova
    wa.cell(row=linha['MLB0000000001'], column=20, value=0.3)
    wa.cell(row=linha['MLB0000000001'], column=col['Preço'], value=12)
    wa.cell(row=linha['MLB0000000001'], column=col['Título'], value='Outro título')  # não editável
    wa.cell(row=linha['MLB0000000003'], column=col['Status'], value='Ativo')  # em revisão: não muda por aqui
    wa.cell(row=linha['MLB0000000004'], column=col['Preço'], value=15)  # em revisão sem mexer no status: preço entra
    wa.cell(row=10, column=col['Preço'], value=99)  # linha de cálculo, sem ID
    pcol = {c.value: c.column for c in wp[1]}
    plinha = {wp.cell(row=n, column=1).value: n for n in range(2, wp.max_row + 1)}
    wp.cell(row=plinha['MLBU2'], column=pcol['Prazo (dias)'], value=10)  # Full: sem prazo
    wp.cell(row=plinha['MLBU2'], column=pcol['Estoque Full'], value=50)  # não editável
    wp.cell(row=plinha['MLBU1'], column=pcol['Estoque local'], value=7)
    for c in range(1, wp.max_column + 1):  # MLBU3 repetido: nenhuma das duas linhas entra
        wp.cell(row=wp.max_row + 1 if c == 1 else wp.max_row, column=c, value=wp.cell(row=plinha['MLBU3'], column=c).value)
    wp.cell(row=plinha['MLBU3'], column=pcol['Estoque local'], value=1)
    wb.save(arq)
    plano = comparar.comparar(arq)
    assert sorted((m['id'], m['campo'], m['depois']) for m in plano['mudancas']) == [
        ('MLB0000000001', 'preco', 12.0), ('MLB0000000004', 'preco', 15.0), ('MLBU1', 'estoque_local', 7)]
    assert [(e['aba'], e['id']) for e in plano['erros']] == [('Produtos', 'MLBU3')]
    assert len(plano['avisos']) == 2 and all('ignorei' in a for a in plano['avisos'])
    arq.unlink()


def test_mudanca_marca_e_modelo_dos_atributos():
    from app.ferramentas.mudanca import atributo, colunas, COLS_ANUNCIOS, COLS_PRODUTOS
    b = {'attributes': [{'id': 'BRAND', 'value_name': 'Marca X'}, {'id': 'MODEL', 'value_name': 'M-1'}]}
    assert (atributo(b, 'BRAND'), atributo(b, 'MODEL'), atributo({}, 'BRAND')) == ('Marca X', 'M-1', '')
    for cols, aba in ((COLS_ANUNCIOS, 'Anúncios'), (COLS_PRODUTOS, 'Produtos')):
        assert {'marca', 'modelo'} <= {c[1] for c in colunas(cols, ['marca', 'modelo'], aba)}
        assert not any(c[2] for c in cols if c[1] in ('marca', 'modelo'))  # só consulta


def test_mudanca_busca_em_revisao_como_pending():
    from app.ferramentas.mudanca import baixar

    class C:
        def __init__(self):
            self.pedidos = []

        def get(self, url, params):
            self.pedidos.append(params)
            if 'scroll_id' in params:
                return {'results': []}
            return {'results': ['MLB0000000001'], 'scroll_id': 'x'}

    c = C()
    assert baixar.listar(c, 1, 'under_review') == ['MLB0000000001']
    assert c.pedidos[0]['status'] == 'pending'
    baixar.listar(c, 1, 'paused')
    assert c.pedidos[-1]['status'] == 'paused'


def test_margem_tira_anuncio_excluido(tmp_path):
    from app.ferramentas.margem import coleta

    class Cliente:
        def get(self, caminho, params=None, repetir_403=True):
            return [{'code': 200, 'body': {'id': 'MLB0000000001', 'status': 'active', 'price': 10}},
                    {'code': 200, 'body': {'id': 'MLB0000000002', 'status': 'inactive', 'sub_status': ['forbidden', 'deleted']}}]

    db = coleta.abrir_db(tmp_path / 'm.db')
    db.executemany('INSERT INTO itens (id, ordem) VALUES (?, ?)', [('MLB0000000001', 1), ('MLB0000000002', 2)])
    coleta.etapa_base(db, Cliente())
    assert [r['id'] for r in db.execute('SELECT id FROM itens')] == ['MLB0000000001']


def test_mudanca_historico(cliente):
    from app.ferramentas import mudanca
    from app.ferramentas.mudanca import historico
    for arq in mudanca.DADOS.glob('resultado-*.json'):
        arq.unlink()
    mudanca.SAIDAS.mkdir(parents=True, exist_ok=True)
    (mudanca.SAIDAS / 'mudanca-2026-01-02_1000.xlsx').write_bytes(b'antes')
    (mudanca.DADOS / 'recebida-2026-01-02_101500.xlsx').write_bytes(b'depois')
    (mudanca.DADOS / 'recebida-2026-01-02_103000.xlsx').write_bytes(b'outra')
    mud = {'nivel': 'anuncio', 'id': 'MLB0000000001', 'sku': 'ABC-001', 'campo': 'preco', 'antes': 10, 'depois': 12,
           'resultado': 'ok', 'motivo': ''}
    # rodada antiga: o resultado não guarda as planilhas (vêm do plano e do horário do envio)
    mudanca.gravar_json(mudanca.DADOS / 'plano-20260102100000.json',
                        {'id': '20260102100000', 'criado': '2026-01-02T10:15:01', 'planilha': 'mudanca-2026-01-02_1000.xlsx'})
    res = {'id': '20260102100000', 'aplicado': '2026-01-02T10:20:00', 'contagem': {'ok': 1}, 'mudancas': [mud]}
    mudanca.gravar_json(mudanca.DADOS / 'resultado-20260102100000.json', res)
    r, = cliente.get('/ferramentas/api/mudanca/historico').get_json()['rodadas']
    assert (r['antes'], r['depois']) == ('mudanca-2026-01-02_1000.xlsx', 'recebida-2026-01-02_101500.xlsx')
    arq = cliente.get(f'/ferramentas/arquivos/mudanca/depois/{r["chave"]}')
    assert arq.data == b'depois' and 'mudanca-2026-01-02_1000-editada.xlsx' in arq.headers['Content-Disposition']
    assert cliente.get(f'/ferramentas/api/mudanca/historico/{r["chave"]}').get_json()['mudancas'] == [mud]

    # a mesma planilha aplicada de novo não apaga a rodada anterior
    historico.guardar_anterior('20260102100000')
    mudanca.gravar_json(mudanca.DADOS / 'resultado-20260102100000.json',
                        {**res, 'aplicado': '2026-01-02T10:40:00', 'planilha': 'mudanca-2026-01-02_1000.xlsx',
                         'recebida': 'recebida-2026-01-02_103000.xlsx'})
    rodadas = cliente.get('/ferramentas/api/mudanca/historico').get_json()['rodadas']
    assert [(x['aplicado'][11:16], x['depois'][20:26]) for x in rodadas] == [('10:40', '103000'), ('10:20', '101500')]
    assert cliente.get('/ferramentas/api/mudanca/historico/ultimo').status_code == 404
    assert cliente.get('/ferramentas/arquivos/mudanca/depois/123').status_code == 404
