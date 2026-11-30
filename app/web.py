"""Site do ml-app: registra as abas (cada uma num blueprint), os arquivos estáticos e o /saude."""
import json
import logging
import time
from pathlib import Path

from flask import Flask, jsonify, redirect, request, send_from_directory

from app import config
from app.boletos import rotas as boletos
from app.contas import rotas as contas
from app.dash import rotas as dash
from app.estoque import rotas as estoque
from app.etiquetas import rotas as etiquetas
from app.ferias import rotas as ferias
from app.ferramentas import rotas as ferramentas
from app.full import rotas as full
from app.projecao import rotas as projecao

log = logging.getLogger('web')
METODOS = ['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS']


def _menu():
    return json.loads(config.MENU.read_text(encoding='utf-8'))


def create_app():
    app = Flask(__name__, static_folder='static', static_url_path='/assets')
    app.config['MAX_CONTENT_LENGTH'] = 40 * 1024 * 1024
    app.json.ensure_ascii = False

    for aba in (dash, projecao, ferramentas, etiquetas, estoque, boletos, full, ferias, contas):
        app.register_blueprint(aba.criar_blueprint())
    app.register_blueprint(boletos.criar_blueprint_home())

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

    @app.get('/')
    def raiz():
        return redirect('/dash/')

    # Vendas virou Projeção: links e favoritos antigos continuam funcionando (308 mantém o método do POST)
    @app.route('/vendas', defaults={'resto': ''}, methods=METODOS, strict_slashes=False)
    @app.route('/vendas/<path:resto>', methods=METODOS)
    def vendas_antigo(resto):
        destino = '/projecao/' + resto + (f'?{request.query_string.decode()}' if request.query_string else '')
        return redirect(destino, 308)

    @app.get('/saude')
    def saude():
        """Para a homepage e o healthcheck: o site respondendo e o worker vivo (heartbeat)."""
        try:
            idade = time.time() - Path(config.HEARTBEAT).stat().st_mtime
        except FileNotFoundError:
            idade = None
        problemas = [] if idade is not None and idade < 120 else ['Worker parado']
        return jsonify({'status': 'erro' if problemas else 'ok', 'problems': problemas, 'worker': not problemas,
                        'heartbeat_s': idade}), 503 if problemas else 200

    return app
