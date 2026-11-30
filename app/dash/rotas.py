"""Dash (em /dash/): painel ao vivo. A tela pede dois blocos separados:

- banco (a cada 30 s): vendas do dia, eventos do webhook, boletos, saúde do ml-jrf, tokens, resumo da fila e o sinal;
- ml (a cada 2 min, com cache; forcar=1 ignora o cache): perguntas, reclamações e o resumo das Etiquetas.

A fila do webhook (reprocessar e descartar) e os logs do ml-jrf abrem em modal. A API mantém o formato do antigo
api.php ("erro" nas falhas).
"""
import logging

from flask import Blueprint, jsonify, render_template, request

from app import config, db
from app.dash import banco, ml, sistema

log = logging.getLogger('dash')
ESCRITA = {'responder', 'reprocessar', 'descartar'}


class Invalido(ValueError):
    def __init__(self, texto, codigo=400):
        super().__init__(texto)
        self.codigo = codigo


def _banco():
    with db.conectar('ml_jrf') as con:
        return {'kpis': banco.kpis(con), 'eventos': banco.eventos(con), 'boletos': banco.boletos(con),
                'saude': sistema.saude(), 'tokens': sistema.tokens(), 'fila': sistema.resumo(con),
                'sinal': banco.sinal(con), 'expediente': banco.expediente(con)}


def _responder(entrada):
    try:
        pergunta = int(entrada.get('pergunta') or 0)
    except (TypeError, ValueError):
        pergunta = 0
    texto = str(entrada.get('texto') or '').strip()
    if not pergunta or not texto or len(texto) > 2000:
        raise Invalido('Escreva uma resposta de até 2000 caracteres.')
    ml.responder(pergunta, texto)
    log.warning('Dash: %s respondeu a pergunta %s', config.USUARIO, pergunta)
    return {'ok': True}


def _reprocessar(entrada):
    todas = bool(entrada.get('todas'))
    id_ = int(entrada['id']) if entrada.get('id') else None
    if not todas and not id_:
        raise Invalido('Informe o id.')
    with db.transacao('ml_jrf') as con:
        n = sistema.reprocessar(con, None if todas else id_)
    log.warning('Fila: %s reprocessou %s (%s)', config.USUARIO, 'todas as falhas' if todas else f'#{id_}', n)
    return {'ok': True, 'alterados': n}


def _descartar(entrada):
    id_ = int(entrada.get('id') or 0)
    if not id_:
        raise Invalido('Informe o id.')
    with db.transacao('ml_jrf') as con:
        n = sistema.descartar(con, id_, config.USUARIO)
    log.warning('Fila: %s descartou #%s (%s)', config.USUARIO, id_, n)
    return {'ok': True, 'alterados': n}


def _fila(_):
    with db.conectar('ml_jrf') as con:
        return sistema.fila(con)


ROTAS = {
    'banco': lambda e: _banco(),
    'ml': lambda e: ml.dados(forcar=request.args.get('forcar') == '1'),
    'responder': _responder,
    'fila': _fila,
    'reprocessar': _reprocessar,
    'descartar': _descartar,
    'logs': lambda e: {'logs': sistema.logs()},
}


def criar_blueprint():
    app = Blueprint('dash', __name__, url_prefix='/dash')

    @app.get('/')
    def pagina():
        return render_template('dash.html', pagina='/dash/')

    @app.route('/api/<rota>', methods=['GET', 'POST'])
    def api(rota):
        try:
            if rota not in ROTAS:
                raise Invalido('Rota desconhecida.', 404)
            entrada = {}
            if rota in ESCRITA:
                # Ações gravam: só POST com JSON
                if request.method != 'POST' or not request.is_json:
                    raise Invalido('Use POST com JSON.', 405)
                entrada = request.get_json(silent=True) or {}
            return jsonify(ROTAS[rota](entrada))
        except Invalido as e:
            return jsonify({'erro': str(e)}), e.codigo
        except Exception as e:
            log.exception('Dash (%s)', rota)
            if rota == 'responder':
                return jsonify({'erro': str(e)}), 502
            return jsonify({'erro': 'Não foi possível atualizar o painel.'}), 500

    return app
