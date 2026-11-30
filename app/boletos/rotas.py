"""Boletos (em /boletos/) e o resumo dos cards da home (/home/resumo.php). Banco ml_boletos.

A API mantém o formato do antigo api.php: "erro" (e "erros" por boleto) nas falhas, "sucesso" no que deu certo,
e as linhas da tabela como o PHP devolvia (valor em texto com 2 casas, datas em texto).
"""
import ipaddress
import logging
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from flask import Blueprint, abort, jsonify, redirect, render_template, request

from app import config, db
from app.boletos import regras

log = logging.getLogger('boletos')
ERRO_GERAL = 'Não foi possível concluir a operação. Tente novamente.'
MESES = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez']


def _json(valor):
    """Campo do banco no formato que o PHP devolvia."""
    if isinstance(valor, Decimal):
        return f'{valor:.2f}'
    if isinstance(valor, datetime):
        return valor.strftime('%Y-%m-%d %H:%M:%S')
    if isinstance(valor, date):
        return valor.isoformat()
    return valor


def listar(con, dia=None):
    linhas = db.consultar(con, 'SELECT * FROM boletos WHERE deleted_at IS NULL')
    feriados = regras.feriados(con)
    saida = []
    for b in linhas:
        real = regras.vencimento_real(b['data_vencimento'], feriados)
        dias = regras.dias_ate(real, dia)
        item = {k: _json(v) for k, v in b.items()}
        item.update(data_vencimento_real=real.isoformat(), dias=dias,
                    nivel=regras.nivel(bool(b['pago']), bool(b['agendado']), dias))
        saida.append(item)
    return saida


def adicionar(con, boletos, usuario=config.USUARIO):
    """Grava um ou mais boletos, tudo ou nada. Com placeholder_id, preenche esse boleto em vez de criar outro."""
    if not isinstance(boletos, list) or not boletos:
        return {'erro': 'Nenhum boleto informado.'}
    erros, codigos, placeholders = [], set(), set()
    for indice, b in enumerate(boletos):
        ph = b.get('placeholder_id')
        if ph:
            if ph in placeholders:
                erros.append({'indice': indice, 'erro': 'Este boleto existente já está sendo atualizado por outro item da lista.'})
                continue
            livre = db.um(con, "SELECT id FROM boletos WHERE id = %s AND deleted_at IS NULL AND pago = 0 AND valor = 0 "
                               "AND (codigo_boleto IS NULL OR codigo_boleto = '')", [ph])
            if not livre:
                erros.append({'indice': indice, 'erro': 'O boleto existente mudou ou já foi preenchido. Recarregue a página e tente novamente.'})
                continue
            placeholders.add(ph)
        codigo = b.get('codigo_boleto') or ''
        if codigo == '':
            continue
        if codigo in codigos:
            erros.append({'indice': indice, 'erro': 'Código repetido em outro boleto desta lista.'})
            continue
        codigos.add(codigo)
        if db.um(con, 'SELECT id FROM boletos WHERE codigo_boleto = %s AND deleted_at IS NULL', [codigo]):
            erros.append({'indice': indice, 'erro': 'Código de boleto já cadastrado em outro registro ativo.'})
    if erros:
        return {'erro': 'Corrija os boletos indicados. Nada foi salvo.', 'erros': erros}
    with con.cursor() as cur:
        for b in boletos:
            campos = [b['data_vencimento'], b['descricao'], b.get('codigo_boleto') or None, b['valor'], usuario]
            if b.get('placeholder_id'):
                cur.execute('UPDATE boletos SET data_vencimento = %s, descricao = %s, codigo_boleto = %s, valor = %s, '
                            'updated_by = %s WHERE id = %s AND deleted_at IS NULL', campos + [b['placeholder_id']])
            else:
                cur.execute('INSERT INTO boletos (data_vencimento, descricao, codigo_boleto, valor, created_by) '
                            'VALUES (%s, %s, %s, %s, %s)', campos)
    return {'sucesso': True, 'quantidade': len(boletos)}


def editar(con, b, usuario=config.USUARIO):
    if b.get('codigo_boleto') and db.um(con, 'SELECT id FROM boletos WHERE codigo_boleto = %s AND id != %s '
                                             'AND deleted_at IS NULL', [b['codigo_boleto'], b['id']]):
        return {'erro': 'Código de boleto já cadastrado em outro registro ativo.'}
    with con.cursor() as cur:
        cur.execute('UPDATE boletos SET data_vencimento = %s, descricao = %s, codigo_boleto = %s, valor = %s, '
                    'updated_by = %s WHERE id = %s AND deleted_at IS NULL',
                    [b['data_vencimento'], b['descricao'], b.get('codigo_boleto') or None, b['valor'], usuario, b['id']])
    return {'sucesso': True}


def mudar_status(con, b, usuario=config.USUARIO):
    """Marca pago ou agendado. Pago também marca agendado."""
    campo = 'pago' if b.get('campo') == 'pago' else 'agendado'
    with con.cursor() as cur:
        if campo == 'pago' and str(b.get('valor')) == '1':
            cur.execute('UPDATE boletos SET pago = 1, agendado = 1, updated_by = %s WHERE id = %s', [usuario, b['id']])
        else:
            cur.execute(f'UPDATE boletos SET {campo} = %s, updated_by = %s WHERE id = %s', [b['valor'], usuario, b['id']])
    return {'sucesso': True}


def apagar(con, b, usuario=config.USUARIO):
    with con.cursor() as cur:
        cur.execute('UPDATE boletos SET deleted_at = NOW(), deleted_by = %s WHERE id = %s', [usuario, b['id']])
    return {'sucesso': True}


ACOES = {'adicionar': lambda con, c: adicionar(con, c.get('boletos')), 'editar': editar, 'status': mudar_status,
         'apagar': apagar}


def resumo_home(con, agora=None):
    """Boletos em aberto por nível, se o mês atual das contas foi salvo e as vendas de hoje e do mês."""
    agora = agora or datetime.now(regras.FUSO)
    feriados = regras.feriados(con)
    niveis = {'critico': 0, 'urgente': 0, 'atencao': 0}
    for b in db.consultar(con, 'SELECT data_vencimento, agendado FROM ml_boletos.boletos WHERE pago = 0 AND deleted_at IS NULL'):
        dias = regras.dias_ate(regras.vencimento_real(b['data_vencimento'], feriados), agora.date())
        n = regras.nivel(False, bool(b['agendado']), dias)
        if n in niveis:
            niveis[n] += 1
    mes = agora.date().replace(day=1)
    salvo = bool(db.um(con, 'SELECT 1 AS ok FROM contas_pessoais.meses_salvos WHERE username = %s AND mes = %s',
                       [config.USUARIO, mes]))
    # Mesma contagem da Projeção: um carrinho (pack) é uma venda, canceladas ficam de fora
    vendas = db.um(con, 'SELECT COUNT(DISTINCT CASE WHEN data_venda >= %s THEN COALESCE(pack_id, id) END) AS hoje, '
                        'COUNT(DISTINCT COALESCE(pack_id, id)) AS mes FROM ml_vendas.pedidos '
                        'WHERE NOT cancelada AND data_venda >= %s', [agora.date(), mes])
    sinc = db.um(con, 'SELECT MAX(fim) AS fim FROM ml_vendas.sincronizacoes WHERE erro IS NULL AND fim IS NOT NULL')['fim']
    return {
        'boletos': niveis,
        'vendas': {'hoje': int(vendas['hoje'] or 0), 'mes': int(vendas['mes'] or 0), 'atualizado': _json(sinc)},
        'contas': {'mes': mes.isoformat(), 'rotulo': f'{MESES[agora.month - 1]}/{agora:%y}', 'salvo': salvo},
    }


def _rede_local():
    """O resumo só responde na rede de casa, sem passar pela Cloudflare."""
    if request.headers.get('CF-Connecting-IP') or request.headers.get('CF-Ray'):
        return False
    try:
        ip = ipaddress.ip_address(request.remote_addr or '')
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


def criar_blueprint():
    app = Blueprint('boletos', __name__, url_prefix='/boletos', static_folder='static', static_url_path='/')

    @app.context_processor
    def _versao():
        def versao_boletos(nome):  # ?v= muda quando o arquivo muda
            try:
                return int((Path(app.static_folder) / nome).stat().st_mtime)
            except FileNotFoundError:
                return 0
        return {'versao_boletos': versao_boletos}

    @app.get('/')
    def pagina():
        return render_template('boletos.html', pagina='/boletos/', niveis=regras.NIVEIS)

    @app.get('/insights/')
    def insights():
        return render_template('boletos_insights.html', pagina='/boletos/')

    @app.get('/index.php')
    @app.get('/insights.php')
    def antigo():
        return redirect('/boletos/insights/' if request.path.endswith('insights.php') else '/boletos/', 301)

    @app.get('/api/listar')
    def api_listar():
        try:
            with db.conectar('ml_boletos') as con:
                return jsonify(listar(con))
        except Exception:
            log.exception('Falha ao listar os boletos')
            return jsonify({'erro': ERRO_GERAL})

    @app.post('/api/<acao>')
    def api_acao(acao):
        if acao not in ACOES:
            return jsonify({'erro': 'Ação inválida'})
        corpo = request.get_json(force=True, silent=True) or {}
        try:
            with db.transacao('ml_boletos') as con:
                resposta = ACOES[acao](con, corpo)
                if 'erro' in resposta:
                    con.rollback()
                return jsonify(resposta)
        except Exception:
            log.exception('Falha em %s', acao)
            return jsonify({'erro': ERRO_GERAL})

    return app


def criar_blueprint_home():
    app = Blueprint('home', __name__)

    @app.get('/home/resumo.php')
    def resumo():
        if not _rede_local():
            abort(404)
        with db.conectar('ml_boletos') as con:
            resp = jsonify(resumo_home(con))
        resp.headers['Cache-Control'] = 'no-store'
        return resp

    return app
