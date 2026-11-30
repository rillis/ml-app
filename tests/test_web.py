"""Páginas em Flask, redirecionamentos, repasse ao PHP e /saude."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app import config, web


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


class _PHPFalso(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _responder(self):
        corpo = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        if self.path.startswith('/sair'):
            self.send_response(302)
            self.send_header('Location', '/dash/')
            self.end_headers()
            return
        if self.path.startswith('/nada'):
            self.send_response(404)
            self.end_headers()
            return
        saida = json.dumps({'metodo': self.command, 'caminho': self.path, 'corpo': corpo.decode(),
                            'host': self.headers.get('Host'), 'cookie': self.headers.get('Cookie'),
                            'encoding': self.headers.get('Accept-Encoding')}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Set-Cookie', 'a=1; Path=/')
        self.send_header('Set-Cookie', 'b=2; Path=/')
        self.send_header('Content-Length', str(len(saida)))
        self.end_headers()
        self.wfile.write(saida)

    do_GET = do_POST = _responder


@pytest.fixture()
def php_falso(monkeypatch):
    srv = ThreadingHTTPServer(('127.0.0.1', 0), _PHPFalso)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, 'PHP_URL', f'http://127.0.0.1:{srv.server_port}')
    yield
    srv.shutdown()


def test_repasse_ao_php(cliente, php_falso):
    cliente.set_cookie('PHPSESSID', 'xyz', domain='dash.rillis.com.br')
    r = cliente.post('/projecao/api.php?action=atualizar&x=1', data='{"a":1}', content_type='application/json',
                     headers={'Host': 'dash.rillis.com.br'})
    assert r.status_code == 200
    eco = r.get_json()
    assert eco['metodo'] == 'POST'
    assert eco['caminho'] == '/projecao/api.php?action=atualizar&x=1'
    assert eco['corpo'] == '{"a":1}'
    assert eco['host'] == 'dash.rillis.com.br'
    assert 'PHPSESSID=xyz' in eco['cookie']
    assert r.headers.getlist('Set-Cookie') == ['a=1; Path=/', 'b=2; Path=/']
    assert eco['encoding'] == 'identity'  # quem não pediu compressão não recebe gzip


def test_repasse_mantem_compressao_pedida(cliente, php_falso):
    assert cliente.get('/x', headers={'Accept-Encoding': 'gzip, br'}).get_json()['encoding'] == 'gzip, br'


def test_repasse_nao_segue_redirect_e_mantem_status(cliente, php_falso):
    r = cliente.get('/sair')
    assert r.status_code == 302 and r.headers['Location'] == '/dash/'
    assert cliente.get('/nada').status_code == 404


def test_php_fora_do_ar(cliente):
    r = cliente.get('/dash/')
    assert r.status_code == 502
    assert 'indisponíveis' in r.get_data(as_text=True)


def test_saude_sem_worker_e_sem_php(cliente):
    r = cliente.get('/saude')
    assert r.status_code == 503
    assert r.get_json()['worker'] is False and r.get_json()['php'] is False


def test_assets_e_favicon(cliente):
    assert cliente.get('/assets/ui.js').status_code == 200
    assert cliente.get('/assets/js/margem.js').status_code == 200
    assert cliente.get('/favicon.ico').status_code == 200
