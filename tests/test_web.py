"""Páginas, barra do topo, redirecionamentos e /saude."""
import json

import pytest

from app import config


@pytest.mark.parametrize('caminho, texto', [
    ('/margem/', 'Simulador'), ('/clonar/', 'Buscar anúncios sem par'),
    ('/mudanca/', 'Baixar a planilha'), ('/etiquetas/', 'Histórico'),
])
def test_paginas_flask(cliente, caminho, texto):
    r = cliente.get(caminho)
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert texto in html
    # barra global: links diretos e os dois menus
    for item in ('/dash/', '/projecao/', '/margem/', '/mudanca/', '/clonar/', '/contas/'):
        assert f'href="{item}"' in html
    assert html.count('data-menu') >= 2
    assert f'href="{caminho}" aria-current="page"' in html


def test_menu_json_valido():
    menu = json.loads(config.MENU.read_text(encoding='utf-8'))
    caminhos = [m['caminho'] for m in menu if 'caminho' in m] + [i['caminho'] for m in menu for i in m.get('itens', [])]
    assert len(caminhos) == len(set(caminhos)) == 11
    assert all(c.startswith('/') and c.endswith('/') for c in caminhos)


@pytest.mark.parametrize('origem, destino', [
    ('/vendas', '/projecao/'), ('/vendas/', '/projecao/'),
    ('/vendas/api.php?action=atualizar', '/projecao/api.php?action=atualizar'),
])
def test_vendas_vira_projecao(cliente, origem, destino):
    r = cliente.post(origem)
    assert r.status_code == 308  # mantém o POST
    assert r.headers['Location'].endswith(destino)


def test_saude(cliente, dados):
    r = cliente.get('/saude')
    assert r.status_code == 503 and r.get_json()['problems'] == ['Worker parado']
    (dados / 'heartbeat').touch()
    d = cliente.get('/saude').get_json()
    assert (d['status'], d['problems'], d['worker']) == ('ok', [], True) and d['heartbeat_s'] < 5
    (dados / 'heartbeat').unlink()


def test_raiz_e_endereco_desconhecido(cliente):
    assert cliente.get('/').headers['Location'].endswith('/dash/')
    assert cliente.get('/nao/existe').status_code == 404


def test_assets_e_favicon(cliente):
    assert cliente.get('/assets/ui.js').status_code == 200
    assert cliente.get('/assets/js/margem.js').status_code == 200
    assert cliente.get('/favicon.ico').status_code == 200
