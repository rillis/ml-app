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
