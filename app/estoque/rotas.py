"""Estoque local por SKU, com histórico (em /estoque/). Banco ml_estoque.

A API mantém o formato do antigo api.php (chave "error" nos erros, "removido"/"pedido" na remoção), porque a aba
Etiquetas também dá baixa por ela.
"""
from pathlib import Path

from flask import Blueprint, jsonify, render_template, request

from app import config, db

SKUS = Path(__file__).with_name('skus.csv')  # sugestões do campo SKU (primeira linha é o cabeçalho)


def skus_sugeridos():
    linhas = SKUS.read_text(encoding='utf-8').splitlines()[1:]
    return [l.split(',')[0].strip().upper() for l in linhas if l.strip()]


class Recusado(Exception):
    """Movimento que não pode ser feito (a mensagem vai para a tela)."""


def movimentar(con, acao, sku, qtd, usuario=config.USUARIO):
    """Soma ou tira qtd do SKU e grava o histórico, na transação de con (quem chama faz o commit).

    Remover mais do que tem tira só o que tem; o histórico registra o que saiu de fato.
    Devolve {'success': True} e, na remoção, também 'removido' e 'pedido'.
    """
    linha = db.um(con, 'SELECT qtd FROM estoque WHERE sku = %s FOR UPDATE', [sku])
    antes = int(linha['qtd']) if linha else 0
    if acao == 'adicionar':
        movido, nova, tipo = qtd, antes + qtd, 'ADD'
    else:
        movido = min(antes, qtd)
        if movido == 0:
            raise Recusado('Este item já está sem estoque.')
        nova, tipo = antes - movido, 'REM'
    with con.cursor() as cur:
        if linha:
            cur.execute('UPDATE estoque SET qtd = %s, updated_by = %s WHERE sku = %s', [nova, usuario, sku])
        else:
            cur.execute('INSERT INTO estoque (sku, updated_by, qtd) VALUES (%s, %s, %s)', [sku, usuario, nova])
        cur.execute('INSERT INTO historico (username, tipo, sku, qtd, antes) VALUES (%s, %s, %s, %s, %s)',
                    [usuario, tipo, sku, movido, antes])
    resposta = {'success': True}
    if tipo == 'REM':
        resposta.update(removido=movido, pedido=qtd)
    return resposta


def criar_blueprint():
    app = Blueprint('estoque', __name__, url_prefix='/estoque')

    @app.get('/')
    def pagina():
        return render_template('estoque.html', pagina='/estoque/', skus=skus_sugeridos())

    @app.get('/api/listar')
    def listar():
        with db.conectar('ml_estoque') as con:
            linhas = db.consultar(con, 'SELECT sku, qtd FROM estoque')
        return jsonify([{'sku': l['sku'], 'qtd': int(l['qtd'])} for l in linhas])

    @app.get('/api/historico')
    def historico():
        with db.conectar('ml_estoque') as con:
            linhas = db.consultar(con, 'SELECT username AS user, tipo, sku, qtd, created_at FROM historico '
                                       'ORDER BY id DESC LIMIT 10')
        return jsonify([{'hora': l['created_at'].strftime('%H:%M:%S') if l['created_at'] else '',
                         'user': l['user'], 'tipo': l['tipo'], 'sku': l['sku'], 'qtd': int(l['qtd'])} for l in linhas])

    @app.post('/api/<acao>')
    def mover(acao):
        if acao not in ('adicionar', 'remover'):
            return jsonify({'error': 'Ação desconhecida'}), 404
        corpo = request.get_json(force=True, silent=True) or {}
        sku = str(corpo.get('sku') or '').strip().upper()
        try:
            qtd = int(corpo.get('qtd') or 0)
        except (TypeError, ValueError):
            qtd = 0
        if not sku or len(sku) > 100 or qtd <= 0:
            return jsonify({'error': 'Dados inválidos'}), 400
        try:
            with db.transacao('ml_estoque') as con:
                return jsonify(movimentar(con, acao, sku, qtd))
        except Recusado as e:
            return jsonify({'error': str(e)}), 409
        except Exception:
            return jsonify({'error': 'Erro ao processar alteração no banco'}), 500

    return app
