"""Mensagem de vendas para o fornecedor."""
from app.etiquetas import config, mensagem


def test_por_extenso():
    assert mensagem.por_extenso(1) == 'uma'
    assert mensagem.por_extenso(22) == 'vinte e duas'
    assert mensagem.por_extenso(100) == 'cem'
    assert mensagem.por_extenso(1001) == 'mil e uma'


def test_tratar_item_kit_e_trocas():
    assert mensagem.tratar_item('2x KF-101', 3) == ('KF-101', 6)
    assert mensagem.tratar_item('Kfi-200', 1) == ('KF-200', 1)


def test_gerar_mensagem():
    texto, avisos, vendidos = mensagem.gerar([
        {'comprador': 'Ana', 'itens': [{'sku': 'KF-101', 'qtd': 1}, {'sku': '2x KA-250', 'qtd': 1}]},
        {'comprador': 'Bia', 'itens': [{'sku': '', 'titulo': 'Chave', 'qtd': 1}]},
    ])
    linhas = texto.split('\n')
    assert linhas[0] == mensagem.SAUDACAO
    assert linhas[1] == '- Ana: 1x KF-101 + *2x* KA-250 *(duas unidades)*'
    assert linhas[2] == '- Bia: 1x Chave'
    assert avisos == ['Bia: anúncio sem SKU (Chave).']
    assert vendidos[1] == ('Ana', 'KA-250', 2)


def test_dados_e_link_do_painel(dados):
    assert config.DATA_DIR == dados / 'etiquetas'
    assert config.SITE_URL == 'https://painel.example/etiquetas/'
    assert config.DB_NAME == 'ml_estoque'


class _MLFalso:
    """ML de mentira para o lote: emite NF (ou falha), autoriza quando liberado e libera a etiqueta."""
    uid = 1

    def __init__(self):
        self.falhar_emissao = True
        self.autorizar = False
        self.notas = {}

    def envio(self, envio_id):
        pronta = self.notas.get(envio_id) == 'authorized'
        return {'status': 'ready_to_ship', 'substatus': 'ready_to_print' if pronta else 'invoice_pending'}

    def get_or_none(self, caminho):
        return None

    def post_uma_vez(self, caminho, corpo):
        oid = corpo['orders'][0]
        if self.falhar_emissao and oid == 'p1':
            return 500, {'message': 'UNKNOWN_ERROR'}
        self.notas[oid] = 'pending_authorization'
        return 201, {'id': oid}

    def get(self, caminho):
        oid = caminho.rsplit('/', 1)[1]
        if self.autorizar:
            self.notas[oid] = 'authorized'
        return {'status': self.notas[oid], 'invoice_number': 100}


def test_tentar_de_novo_venda_com_erro_no_lote(monkeypatch):
    import threading
    import time as _time

    import pytest

    from app.etiquetas import processamento

    monkeypatch.setattr(config, 'INTERVALO_CONSULTA', 0.01)
    monkeypatch.setattr(processamento, '_gerar_saida', lambda ml, job: {'erros': []})
    venda = lambda n: {'venda': n, 'pedidos': [f'p{n}'], 'envio_id': f'p{n}', 'comprador': 'X', 'apelido': 'x',
                       'itens': [], 'total': 1}
    processamento.estado.apagar('job')
    processamento.criar([venda(1), venda(2)])
    ml = _MLFalso()
    t = threading.Thread(target=processamento.rodar, args=(ml,))
    t.start()

    def esperar(cond):
        fim = _time.time() + 5
        while not cond(processamento.job_atual()):
            assert _time.time() < fim
            _time.sleep(0.01)

    esperar(lambda j: j['vendas'][0]['etapa'] == 'erro')
    with pytest.raises(ValueError):
        processamento.retentar(2)  # não está com erro
    ml.falhar_emissao = False
    processamento.retentar(1)
    esperar(lambda j: j['vendas'][0]['etapa'] != 'erro')
    ml.autorizar = True
    t.join(5)
    job = processamento.job_atual()
    assert job['status'] == 'concluido'
    assert [v['etapa'] for v in job['vendas']] == ['pronta', 'pronta']
    with pytest.raises(processamento.LoteEmAndamento):
        processamento.retentar(1)


class _MLBusca:
    """ML de mentira para o lote personalizado."""
    uid = 1
    PEDIDOS = {
        11: {'id': 11, 'status': 'paid', 'pack_id': 99, 'shipping': {'id': 501}, 'date_created': 'x',
             'buyer': {'nickname': 'A'}, 'total_amount': 10, 'order_items': [{'item': {'id': 'MLB1'}, 'quantity': 1}]},
        12: {'id': 12, 'status': 'paid', 'pack_id': 99, 'shipping': {'id': 501}, 'date_created': 'x',
             'buyer': {'nickname': 'A'}, 'total_amount': 5, 'order_items': [{'item': {'id': 'MLB2'}, 'quantity': 2}]},
        20: {'id': 20, 'status': 'paid', 'shipping': {'id': 502}, 'date_created': 'x', 'buyer': {'nickname': 'B'},
             'total_amount': 7, 'order_items': [{'item': {'id': 'MLB3'}, 'quantity': 1}]},
        30: {'id': 30, 'status': 'paid', 'shipping': {'id': 503}, 'date_created': 'x', 'buyer': {'nickname': 'C'},
             'total_amount': 7, 'order_items': [{'item': {'id': 'MLB3'}, 'quantity': 1}]},
    }
    ENVIOS = {501: ('ready_to_ship', 'printed'), 502: ('ready_to_ship', 'invoice_pending'), 503: ('shipped', None)}

    def get_or_none(self, caminho, params=None):
        tipo, cod = caminho.strip('/').split('/')[:2]
        if tipo == 'packs':
            return {'orders': [{'id': 11}, {'id': 12}]} if cod == '99' else None
        if tipo == 'orders':
            return self.PEDIDOS.get(int(cod))
        if tipo == 'users':  # nota do pedido: nenhuma
            return None
        return {'status': True}  # can_invoice

    def get(self, caminho, params=None):
        return self.get_or_none(caminho, params)

    def envio(self, envio_id):
        st, sub = self.ENVIOS[envio_id]
        return {'status': st, 'substatus': sub, 'logistic': {'type': 'xd_drop_off'}}


def test_lote_personalizado_busca_pelos_codigos():
    from app.etiquetas import vendas

    cods = vendas.codigos('#12, 20\n30 , 777777, 99')
    assert cods == ['12', '20', '30', '777777', '99']
    achadas, problemas = vendas.buscar(_MLBusca(), cods)
    # o pedido 12 é do pacote 99: entra uma vez, com os dois pedidos, e é reimpresso
    assert [(v['venda'], v['pedidos'], v['situacao']) for v in achadas] == [
        (99, [11, 12], 'impressa'), (20, [20], 'nf_pendente')]
    assert [p['codigo'] for p in problemas] == ['30', '777777']


def test_cancelar_lote_no_meio(monkeypatch):
    import threading
    import time as _time

    import pytest

    from app.etiquetas import processamento, vendas

    monkeypatch.setattr(config, 'INTERVALO_CONSULTA', 30)  # o cancelamento não espera a próxima consulta
    venda = lambda n: {'venda': n, 'pedidos': [f'p{n}'], 'envio_id': f'p{n}', 'comprador': 'X', 'apelido': 'x',
                       'itens': [], 'total': 1}
    processamento.estado.apagar('job')
    processamento.criar([venda(7), venda(8)])
    ml = _MLFalso()
    ml.falhar_emissao = False
    t = threading.Thread(target=processamento.rodar, args=(ml,))
    t.start()
    fim = _time.time() + 5
    while processamento.job_atual()['vendas'][1]['etapa'] != 'autorizando':
        assert _time.time() < fim
        _time.sleep(0.01)
    processamento.cancelar()
    t.join(5)
    assert not t.is_alive()
    job = processamento.job_atual()
    assert job['status'] == 'cancelado' and job['resultado']['cancelado']
    assert processamento.em_andamento() is None
    with pytest.raises(processamento.LoteEmAndamento):
        processamento.cancelar()
    cancelado = next(h for h in processamento.historico() if h['id'] == job['resultado']['pasta'])
    assert cancelado['cancelado'] and not cancelado['etiquetas']
    assert {'7', '8'}.isdisjoint(vendas.ja_processadas())  # voltam para a lista


def test_situacao_da_nf_na_lista():
    from app.etiquetas import vendas

    class ML:
        uid = 1

        def __init__(self, status):
            self.status = status

        def get_or_none(self, caminho):
            return {'status': self.status} if self.status else None

    v = {'pedidos': [1]}
    assert vendas._situacao_nf(ML(None), v) == vendas.NF_PENDENTE
    assert vendas._situacao_nf(ML('rejected'), v) == vendas.NF_PENDENTE
    assert vendas._situacao_nf(ML('pending_authorization'), v) == vendas.GERANDO_NF
    assert vendas._situacao_nf(ML('authorized'), v) == vendas.AGUARDANDO_ETIQUETA


def test_emitir_sem_lote():
    from app.etiquetas import processamento

    class ML:
        uid = 1

        def __init__(self):
            self.emitidas = []

        def get_or_none(self, caminho):
            return {'id': 9, 'status': 'authorized'} if caminho.endswith('/p1') else None

        def post_uma_vez(self, caminho, corpo):
            oid = corpo['orders'][0]
            if oid == 'p3':
                return 400, {'message': 'falhou'}
            self.emitidas.append(oid)
            return 201, {'id': 1}

    venda = lambda n: {'venda': n, 'pedidos': [f'p{n}'], 'comprador': f'C{n}'}
    ml = ML()
    r = processamento.emitir_avulso(ml, [venda(1), venda(2), venda(3)])
    assert ml.emitidas == ['p2']  # a 1 já tinha nota: não emite de novo
    assert [x['ok'] for x in r] == [True, True, False]
    assert 'falhou' in r[2]['erro']


def test_alerta_so_conta_o_que_depende_de_alguem():
    from app.etiquetas import alerta

    lista = [{'venda': n, 'situacao': s, 'sem_dados_fiscais': f} for n, s, f in [
        (1, 'nf_pendente', True), (2, 'nf_pendente', False), (3, 'gerando_nf', False),
        (4, 'aguardando_etiqueta', False), (5, 'pronta', False), (6, 'pronta', False)]]
    assert [v['venda'] for v in alerta.pendentes_do_alerta(lista, {6})] == [1, 2, 5]


def test_etiqueta_a_liberar_e_historico_por_conta(dados):
    from app.etiquetas import estado, processamento, vendas

    assert vendas.libera_em({'lead_time': {'buffering': {'date': '2026-12-23T00:00:00.000Z'}}}) == '2026-12-23'
    assert vendas.libera_em({'lead_time': {}}) is None
    pasta = config.OUTPUT_DIR / '20990101-0000'
    estado.gravar_json(pasta / 'resultado.json', {'id': 'x', 'conta': 'outra', 'vendas': []})
    try:
        assert any(h.get('conta') == 'outra' for h in processamento.historico('outra'))
        assert not any(h.get('conta') == 'outra' for h in processamento.historico(''))
    finally:
        import shutil
        shutil.rmtree(pasta)


def test_texto_para_copiar_sem_saudacao_e_com_dia_a_liberar():
    from app.etiquetas import mensagem

    texto = mensagem.texto_para_copiar([
        {'comprador': 'Fulano', 'situacao': 'pronta', 'itens': [{'sku': 'ABC-001', 'qtd': 1}]},
        {'comprador': 'Ciclano', 'situacao': 'a_liberar', 'libera_em': '2026-12-23',
         'itens': [{'sku': 'ABC-002', 'qtd': 2}]},
    ])
    assert texto == '- Fulano: 1x ABC-001\n- Libera 23/12: *2x* ABC-002 *(duas unidades)*'



def test_so_etiquetas_tira_o_resumo(tmp_path, monkeypatch):
    from pypdf import PdfReader, PdfWriter
    from pypdf._page import PageObject
    from app.etiquetas import pdfs
    import io

    w = PdfWriter()
    w.add_blank_page(283, 425)   # etiqueta 10x15
    w.add_blank_page(842, 595)   # etiquetas em A4 (conta configurada assim no ML)
    w.add_blank_page(595, 842)   # resumo A4
    origem = tmp_path / 'labels.pdf'
    with open(origem, 'wb') as f:
        w.write(f)
    textos = {842: 'Envio: 1 / Fulano', 595: 'Envio: 1 / Fulano / SKU: ABC-001 / Quantidade: 1'}
    monkeypatch.setattr(PageObject, 'extract_text', lambda self, *a, **k: textos[round(float(self.mediabox.width))])
    paginas = PdfReader(io.BytesIO(pdfs.so_etiquetas(origem))).pages
    assert [round(float(p.mediabox.width)) for p in paginas] == [283, 842]
