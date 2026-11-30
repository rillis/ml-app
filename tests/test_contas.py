"""Contas: as regras de validação herdadas do PHP, a API e as páginas."""
from datetime import date

import pytest

from app.contas import rotas


def test_numeros_como_no_php():
    assert rotas.e_numero('12.5') and rotas.e_numero(3) and rotas.e_numero(' 1e2 ')
    assert not rotas.e_numero('12,5') and not rotas.e_numero(True) and not rotas.e_numero(None)
    assert rotas.inteiro('7', 1, 31) == 7 and rotas.inteiro(5.0) == 5
    assert rotas.inteiro('7.5') is None and rotas.inteiro(32, 1, 31) is None
    assert rotas.vazio('0') and rotas.vazio([]) and not rotas.vazio('a')
    assert rotas.ou_nulo('') is None and rotas.ou_nulo('0') is None and rotas.ou_nulo('x') == 'x'


def test_mes_e_textos():
    assert rotas.ler_mes('2026-11') == date(2026, 11, 1)
    with pytest.raises(rotas.Erro):
        rotas.ler_mes('2026-13')
    assert rotas.mes_menos(date(2026, 2, 1), 3) == date(2025, 11, 1)
    assert rotas.texto_curto('  a \n  b  ', 100) == 'a b' and rotas.texto_curto('abcdef', 3) == 'abc'


def test_api_valida(cliente):
    assert cliente.post('/contas/api/valor', data='x', content_type='text/plain').status_code == 415
    assert cliente.get('/contas/api/salvar').status_code == 405
    r = cliente.post('/contas/api/qualquer', json={})
    assert r.status_code == 400 and r.get_json() == {'erro': 'Ação inválida.'}


def test_todas_as_acoes_do_php():
    assert set(rotas.ACOES) == {'mes', 'valor', 'salvar', 'reabrir', 'contas', 'conta_salvar', 'conta_ativar', 'fatura',
                                'parcelamentos', 'apelido', 'assinaturas', 'assinatura_apelido', 'assinatura_cancelar',
                                'assinatura_remover', 'insights'}


@pytest.mark.parametrize('caminho, aba', [('/contas/', '🗓️ Mês'), ('/contas/parcelas/', '🧾 Parcelas'),
                                          ('/contas/assinaturas/', '🔁 Assinaturas'), ('/contas/insights/', '📊 Insights'),
                                          ('/contas/cadastro/', '⚙️ Gerenciar contas')])
def test_paginas(cliente, caminho, aba):
    html = cliente.get(caminho).get_data(as_text=True)
    assert f'href="{caminho}" aria-current="page"' in html and aba in html and '/contas/comum.js' in html
    assert 'href="/contas/" aria-current="page"' in cliente.get('/contas/').get_data(as_text=True)


def test_enderecos_antigos_e_scripts(cliente):
    assert cliente.get('/contas/parcelas.php').headers['Location'].endswith('/contas/parcelas/')
    assert cliente.get('/contas/index.php').headers['Location'].endswith('/contas/')
    assert cliente.get('/contas/fatura-pdf.js').status_code == 200
