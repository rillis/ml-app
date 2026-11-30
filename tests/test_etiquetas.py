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
    assert config.SITE_URL == 'https://dash.rillis.com.br/etiquetas/'
    assert config.DB_NAME == 'ml_estoque'
