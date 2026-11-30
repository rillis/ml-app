"""Site do ml-app: as abas em Flask e, na frente delas, o repasse para as abas que ainda estão em PHP.

O Flask atende a porta do painel. O que ele não conhece (Dash, Projeção, Full, Férias, Boletos, Estoque e Contas)
vai para o Apache/PHP interno (PHP_URL), com o mesmo método, cabeçalhos, cookies e corpo.
"""
import json
import logging
import os
import time
from pathlib import Path

import requests
from flask import Flask, Response, jsonify, redirect, request, send_from_directory

from app import config
from app.boletos import rotas as boletos
from app.contas import rotas as contas
from app.estoque import rotas as estoque
from app.dash import rotas as dash
from app.etiquetas import rotas as etiquetas
from app.ferias import rotas as ferias
from app.full import rotas as full
from app.projecao import rotas as projecao
from app.ferramentas import rotas as ferramentas

log = logging.getLogger('web')

# Cabeçalhos que valem só para uma conexão: não passam adiante (RFC 7230, 6.1)
SALTO = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'te', 'trailer', 'trailers',
         'transfer-encoding', 'upgrade'}
METODOS = ['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS']

_php = requests.Session()


def _menu():
    return json.loads(config.MENU.read_text(encoding='utf-8'))


def _repassar(caminho):
    """Manda a requisição para o PHP e devolve a resposta dele sem mexer (nem descompactar)."""
    url = f'{config.PHP_URL}/{caminho}'
    cab = {k: v for k, v in request.headers.items() if k.lower() not in SALTO and k.lower() != 'content-length'}
    cab['X-Forwarded-For'] = request.headers.get('X-Forwarded-For') or request.remote_addr or ''
    cab['X-Forwarded-Proto'] = request.headers.get('X-Forwarded-Proto') or request.scheme
    # Sem isso o requests pede gzip por conta própria e o corpo vai compactado para quem não pediu (curl, homepage)
    cab['Accept-Encoding'] = request.headers.get('Accept-Encoding') or 'identity'
    try:
        r = _php.request(request.method, url, params=request.query_string.decode('latin-1') or None,
                         data=request.get_data(), headers=cab, stream=True, allow_redirects=False,
                         timeout=(5, config.PHP_TIMEOUT))
    except requests.RequestException as e:
        log.error('PHP indisponível em %s: %s', url, e)
        return Response('As abas em PHP estão indisponíveis agora. Tente de novo em instantes.', 502,
                        content_type='text/plain; charset=utf-8')
    saida = [(k, v) for k, v in r.raw.headers.items() if k.lower() not in SALTO]
    corpo = r.raw.stream(64 * 1024, decode_content=False)
    return Response(corpo, status=r.status_code, headers=saida, direct_passthrough=True)


def create_app():
    app = Flask(__name__, static_folder='static', static_url_path='/assets')
    app.config['MAX_CONTENT_LENGTH'] = 40 * 1024 * 1024
    app.json.ensure_ascii = False

    app.register_blueprint(ferramentas.criar_blueprint())
    app.register_blueprint(etiquetas.criar_blueprint())
    app.register_blueprint(estoque.criar_blueprint())
    app.register_blueprint(boletos.criar_blueprint())
    app.register_blueprint(boletos.criar_blueprint_home())
    app.register_blueprint(projecao.criar_blueprint())
    app.register_blueprint(full.criar_blueprint())
    app.register_blueprint(ferias.criar_blueprint())
    app.register_blueprint(dash.criar_blueprint())
    app.register_blueprint(contas.criar_blueprint())

    @app.context_processor
    def _contexto():
        estatico = Path(app.static_folder)

        def versao(nome):  # ?v= muda quando o arquivo muda, para o navegador não usar o antigo
            try:
                return int((estatico / nome).stat().st_mtime)
            except FileNotFoundError:
                return 0
        return {'menu': _menu(), 'usuario': config.USUARIO, 'versao': versao, 'pagina': None}

    @app.after_request
    def _sem_cache(resp):
        if '/api/' in request.path:
            resp.headers['Cache-Control'] = 'no-store'
        return resp

    @app.get('/favicon.ico')
    def favicon():
        return send_from_directory(app.static_folder, 'favicon.ico')

    # Vendas virou Projeção: links e favoritos antigos continuam funcionando (308 mantém o método do POST)
    @app.route('/vendas', defaults={'resto': ''}, methods=METODOS, strict_slashes=False)
    @app.route('/vendas/<path:resto>', methods=METODOS)
    def vendas_antigo(resto):
        destino = '/projecao/' + resto + (f'?{request.query_string.decode()}' if request.query_string else '')
        return redirect(destino, 308)

    @app.get('/')
    def raiz():
        return redirect('/dash/')

    @app.get('/saude')
    def saude():
        """Para a homepage e o healthcheck: o site, o worker (heartbeat) e o PHP."""
        try:
            idade = time.time() - Path(config.HEARTBEAT).stat().st_mtime
        except FileNotFoundError:
            idade = None
        worker = idade is not None and idade < 120
        try:
            php = _php.get(config.PHP_URL + '/saude.php', timeout=3).status_code == 200
        except requests.RequestException:
            php = False
        problemas = [texto for falhou, texto in ((not worker, 'Worker parado'), (not php, 'PHP fora do ar')) if falhou]
        return jsonify({'status': 'erro' if problemas else 'ok', 'problems': problemas, 'worker': worker,
                        'heartbeat_s': idade, 'php': php}), 503 if problemas else 200

    @app.route('/<path:caminho>', methods=METODOS)
    def php(caminho):
        return _repassar(caminho)

    return app
