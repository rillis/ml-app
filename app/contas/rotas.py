"""Contas pessoais (em /contas/): contas do mês, faturas de cartão (parcelas e assinaturas), cadastro e insights.

Banco contas_pessoais. A API mantém o formato do antigo api.php ("erro" com o código HTTP nas falhas,
"sucesso" no que deu certo) e as mesmas validações.
"""
import logging
import re
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pymysql
from flask import Blueprint, jsonify, redirect, render_template, request

from app import config, db

FUSO = ZoneInfo('America/Sao_Paulo')
VALOR_MAXIMO = 9999999.99
CARTOES = ('nubank', 'picpay', 'original', 'itau')  # bancos com leitor de fatura em fatura-pdf.js
PARCELAS_POR_FATURA = 200
ASSINATURAS_POR_FATURA = 200
GRAVACAO = {'valor', 'salvar', 'reabrir', 'conta_salvar', 'conta_ativar', 'fatura', 'apelido', 'assinatura_apelido',
            'assinatura_cancelar', 'assinatura_remover'}
PAGINAS = {'mes': ('/contas/', 'contas_mes.html'), 'parcelas': ('/contas/parcelas/', 'contas_parcelas.html'),
           'assinaturas': ('/contas/assinaturas/', 'contas_assinaturas.html'),
           'insights': ('/contas/insights/', 'contas_insights.html'), 'cadastro': ('/contas/cadastro/', 'contas_cadastro.html')}
log = logging.getLogger('contas')
RE_NUMERO = re.compile(r'^\s*[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?\s*$')
RE_INTEIRO = re.compile(r'^\s*[+-]?\d+\s*$')


class Erro(Exception):
    def __init__(self, texto, codigo=400):
        super().__init__(texto)
        self.codigo = codigo


# ------------------------------------------------------------------ validação (as mesmas regras do PHP)

def e_numero(v):
    """is_numeric do PHP: número ou texto numérico (bool não conta)."""
    if isinstance(v, bool):
        return False
    return isinstance(v, (int, float)) or (isinstance(v, str) and bool(RE_NUMERO.match(v)))


def inteiro(v, minimo=None, maximo=None):
    """FILTER_VALIDATE_INT: inteiro (ou texto de inteiro) dentro da faixa; None se não for."""
    if isinstance(v, bool):
        n = int(v)
    elif isinstance(v, int):
        n = v
    elif isinstance(v, float) and v.is_integer():
        n = int(v)
    elif isinstance(v, str) and RE_INTEIRO.match(v):
        n = int(v)
    else:
        return None
    if (minimo is not None and n < minimo) or (maximo is not None and n > maximo):
        return None
    return n


def vazio(v):
    """empty() do PHP."""
    return v in (None, False, 0, '', '0') or v == [] or v == {}


def ou_nulo(texto):
    """$texto ?: null do PHP ('' e '0' viram nulo)."""
    return None if texto in ('', '0') else texto


def texto_curto(valor, limite):
    return re.sub(r'\s+', ' ', str(valor if valor is not None else '')).strip()[:limite]


def ler_mes(valor):
    """'2026-11' -> date(2026, 11, 1)."""
    if not isinstance(valor, str) or not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', valor):
        raise Erro('Mês inválido.')
    return date(int(valor[:4]), int(valor[5:]), 1)


def mes_menos(mes, meses):
    total = mes.year * 12 + mes.month - 1 - meses
    return date(total // 12, total % 12 + 1, 1)


def _f(v):
    return None if v is None else float(v)


def hoje():
    return datetime.now(FUSO).date()


# ------------------------------------------------------------------ consultas

def mes_salvo(con, mes):
    return bool(db.um(con, 'SELECT 1 AS s FROM meses_salvos WHERE username = %s AND mes = %s', [config.USUARIO, mes]))


def lista_contas(con):
    linhas = db.consultar(con, """
        SELECT c.id, c.nome, c.categoria, c.cartao, c.dia_vencimento AS dia, c.ativa,
               (SELECT l.valor FROM lancamentos l WHERE l.conta_id = c.id ORDER BY l.mes DESC LIMIT 1) AS ultimo_valor,
               (SELECT DATE_FORMAT(l.mes, '%%Y-%%m') FROM lancamentos l WHERE l.conta_id = c.id ORDER BY l.mes DESC LIMIT 1) AS ultimo_mes
        FROM contas c WHERE c.username = %s
        ORDER BY c.ativa DESC, c.dia_vencimento IS NULL, c.dia_vencimento, c.nome""", [config.USUARIO])
    return [{'id': int(c['id']), 'nome': c['nome'], 'categoria': c['categoria'], 'cartao': c['cartao'],
             'dia': None if c['dia'] is None else int(c['dia']), 'ativa': bool(c['ativa']),
             'ultimoValor': _f(c['ultimo_valor']), 'ultimoMes': c['ultimo_mes']} for c in linhas]


def parcelas_do_mes(con, mes):
    """Parcelas lançadas no mês e, nas contas ainda sem valor, as previstas pelas compras já conhecidas."""
    u = config.USUARIO
    lancadas = db.consultar(con, """
        SELECT pa.conta_id, pa.id, pa.descricao, pa.apelido, pa.total_parcelas AS total, p.numero, p.valor
        FROM parcelas p JOIN parcelamentos pa ON pa.id = p.parcelamento_id JOIN contas c ON c.id = pa.conta_id
        WHERE c.username = %s AND p.mes = %s ORDER BY COALESCE(pa.apelido, pa.descricao)""", [u, mes])
    previstas = db.consultar(con, """
        SELECT pa.conta_id, pa.id, pa.descricao, pa.apelido, pa.total_parcelas AS total,
               TIMESTAMPDIFF(MONTH, pa.mes_inicio, %s) + 1 AS numero,
               (SELECT u.valor FROM parcelas u WHERE u.parcelamento_id = pa.id ORDER BY u.mes DESC LIMIT 1) AS valor
        FROM parcelamentos pa JOIN contas c ON c.id = pa.conta_id
        WHERE c.username = %s AND pa.mes_inicio <= %s
          AND DATE_ADD(pa.mes_inicio, INTERVAL pa.total_parcelas - 1 MONTH) >= %s
          AND NOT EXISTS (SELECT 1 FROM parcelas p WHERE p.parcelamento_id = pa.id AND p.mes = %s)
          AND NOT EXISTS (SELECT 1 FROM lancamentos l WHERE l.conta_id = pa.conta_id AND l.mes = %s)
        ORDER BY COALESCE(pa.apelido, pa.descricao)""", [mes, u, mes, mes, mes, mes])
    por_conta = {}
    for linhas, prevista in ((lancadas, False), (previstas, True)):
        for p in linhas:
            por_conta.setdefault(int(p['conta_id']), []).append({
                'id': int(p['id']), 'descricao': p['descricao'], 'apelido': p['apelido'], 'numero': int(p['numero']),
                'total': int(p['total']), 'valor': _f(p['valor']), 'prevista': prevista})
    return por_conta


def assinaturas_do_mes(con, mes):
    por_conta = {}
    for a in db.consultar(con, """
            SELECT a.conta_id, a.id, a.descricao, a.apelido, ac.valor
            FROM assinatura_cobrancas ac JOIN assinaturas a ON a.id = ac.assinatura_id JOIN contas c ON c.id = a.conta_id
            WHERE c.username = %s AND ac.mes = %s ORDER BY COALESCE(a.apelido, a.descricao)""", [config.USUARIO, mes]):
        por_conta.setdefault(int(a['conta_id']), []).append(
            {'id': int(a['id']), 'descricao': a['descricao'], 'apelido': a['apelido'], 'valor': float(a['valor'])})
    return por_conta


def assinatura_do_usuario(con, id_):
    a = db.um(con, 'SELECT a.id, a.conta_id, a.descricao FROM assinaturas a JOIN contas c ON c.id = a.conta_id '
                   'WHERE a.id = %s AND c.username = %s', [inteiro(id_) or 0, config.USUARIO])
    if not a:
        raise Erro('Assinatura não encontrada.', 404)
    return a


# ------------------------------------------------------------------ ações

def acao_mes(con, p):
    mes = ler_mes(request.args.get('mes') or datetime.now(FUSO).strftime('%Y-%m'))
    salvo = db.um(con, 'SELECT salvo_em FROM meses_salvos WHERE username = %s AND mes = %s', [config.USUARIO, mes])
    salvo_em = salvo['salvo_em'] if salvo else None
    # Mês salvo mostra só o que foi lançado; mês aberto mostra também as contas ativas
    contas = db.consultar(con, """
        SELECT c.id, c.nome, c.categoria, c.cartao, c.dia_vencimento AS dia, l.valor,
               (SELECT a.valor FROM lancamentos a WHERE a.conta_id = c.id AND a.mes < %s ORDER BY a.mes DESC LIMIT 1) AS anterior,
               (SELECT DATE_FORMAT(a.mes, '%%Y-%%m') FROM lancamentos a WHERE a.conta_id = c.id AND a.mes < %s ORDER BY a.mes DESC LIMIT 1) AS anterior_mes
        FROM contas c LEFT JOIN lancamentos l ON l.conta_id = c.id AND l.mes = %s
        WHERE c.username = %s AND (l.id IS NOT NULL OR (c.ativa = 1 AND %s = 0))
        ORDER BY c.dia_vencimento IS NULL, c.dia_vencimento, c.nome""", [mes, mes, mes, config.USUARIO, 1 if salvo_em else 0])
    parcelas, assinaturas = parcelas_do_mes(con, mes), assinaturas_do_mes(con, mes)
    return {
        'mes': mes.strftime('%Y-%m'), 'hoje': hoje().isoformat(),
        'salvoEm': salvo_em.strftime('%Y-%m-%d %H:%M:%S') if isinstance(salvo_em, datetime) else salvo_em,
        'contas': [{'id': int(c['id']), 'nome': c['nome'], 'categoria': c['categoria'], 'cartao': c['cartao'],
                    'dia': None if c['dia'] is None else int(c['dia']), 'valor': _f(c['valor']),
                    'anterior': _f(c['anterior']), 'anteriorMes': c['anterior_mes'],
                    'parcelas': parcelas.get(int(c['id']), []), 'assinaturas': assinaturas.get(int(c['id']), [])}
                   for c in contas],
    }


def _conta(con, conta_id, campo='id'):
    if conta_id is None:
        return None
    return db.um(con, f'SELECT {campo} FROM contas WHERE id = %s AND username = %s', [conta_id, config.USUARIO])


def acao_valor(con, p):
    mes = ler_mes(p.get('mes'))
    conta_id = inteiro(p.get('conta_id'))
    if not _conta(con, conta_id):
        raise Erro('Conta não encontrada.', 404)
    if mes_salvo(con, mes):
        raise Erro('Este mês já foi salvo. Reabra o mês para alterar.', 409)
    valor = p.get('valor')
    with con.cursor() as cur:
        if valor is None:
            cur.execute('DELETE FROM lancamentos WHERE conta_id = %s AND mes = %s', [conta_id, mes])
        else:
            if not e_numero(valor) or float(valor) < 0 or float(valor) > VALOR_MAXIMO:
                raise Erro('Valor inválido.')
            cur.execute('INSERT INTO lancamentos (conta_id, mes, valor) VALUES (%s, %s, %s) '
                        'ON DUPLICATE KEY UPDATE valor = VALUES(valor)', [conta_id, mes, round(float(valor), 2)])
    return {'sucesso': True}


def acao_salvar(con, p):
    mes = ler_mes(p.get('mes'))
    n = db.um(con, 'SELECT COUNT(*) AS n FROM lancamentos l JOIN contas c ON c.id = l.conta_id '
                   'WHERE c.username = %s AND l.mes = %s', [config.USUARIO, mes])['n']
    if not n:
        raise Erro('Preencha ao menos uma conta antes de salvar o mês.')
    with con.cursor() as cur:
        cur.execute('INSERT IGNORE INTO meses_salvos (username, mes) VALUES (%s, %s)', [config.USUARIO, mes])
    return {'sucesso': True}


def acao_reabrir(con, p):
    mes = ler_mes(p.get('mes'))
    with con.cursor() as cur:
        cur.execute('DELETE FROM meses_salvos WHERE username = %s AND mes = %s', [config.USUARIO, mes])
    return {'sucesso': True}


def acao_contas(con, p):
    return {'contas': lista_contas(con)}


def acao_conta_salvar(con, p):
    nome = str(p.get('nome') or '').strip()
    categoria = str(p.get('categoria') or '').strip()
    dia, cartao = p.get('dia'), p.get('cartao')
    if cartao in ('', None):
        cartao = None
    elif cartao not in CARTOES:
        raise Erro('Cartão inválido.')
    if not nome or len(nome) > 100:
        raise Erro('Informe um nome de até 100 caracteres.')
    if len(categoria) > 60:
        raise Erro('A categoria pode ter até 60 caracteres.')
    if dia in ('', None):
        dia = None
    else:
        dia = inteiro(dia, 1, 31)
        if dia is None:
            raise Erro('O dia de vencimento deve ser de 1 a 31.')
    try:
        with con.cursor() as cur:
            if not vazio(p.get('id')):
                if not _conta(con, p['id']):
                    raise Erro('Conta não encontrada.', 404)
                cur.execute('UPDATE contas SET nome = %s, categoria = %s, cartao = %s, dia_vencimento = %s '
                            'WHERE id = %s AND username = %s', [nome, ou_nulo(categoria), cartao, dia, p['id'], config.USUARIO])
            else:
                cur.execute('INSERT INTO contas (username, nome, categoria, cartao, dia_vencimento) VALUES (%s, %s, %s, %s, %s)',
                            [config.USUARIO, nome, ou_nulo(categoria), cartao, dia])
    except pymysql.IntegrityError:
        raise Erro('Já existe uma conta com este nome.', 409) from None
    return {'sucesso': True}


def acao_conta_ativar(con, p):
    with con.cursor() as cur:
        cur.execute('UPDATE contas SET ativa = %s WHERE id = %s AND username = %s',
                    [0 if vazio(p.get('ativa')) else 1, p.get('id') or 0, config.USUARIO])
    return {'sucesso': True}


def acao_fatura(con, p):
    """Grava o valor da fatura e troca as parcelas e as assinaturas daquele cartão no mês pelas lidas do PDF."""
    mes = ler_mes(p.get('mes'))
    conta_id = inteiro(p.get('conta_id'))
    conta = _conta(con, conta_id, 'cartao')
    if not conta:
        raise Erro('Conta não encontrada.', 404)
    if conta['cartao'] is None:
        raise Erro('Esta conta não está marcada como cartão.')
    if mes_salvo(con, mes):
        raise Erro('Este mês já foi salvo. Reabra o mês para alterar.', 409)
    valor = p.get('valor')
    if valor is not None and (not e_numero(valor) or float(valor) < 0 or float(valor) > VALOR_MAXIMO):
        raise Erro('Valor inválido.')

    recebidas = p.get('parcelas', [])
    if not isinstance(recebidas, list) or len(recebidas) > PARCELAS_POR_FATURA:
        raise Erro('Lista de parcelas inválida.')
    parcelas, chaves = [], set()
    for x in recebidas:
        x = x if isinstance(x, dict) else {}
        descricao, apelido = texto_curto(x.get('descricao'), 150), texto_curto(x.get('apelido'), 100)
        numero, total = inteiro(x.get('numero'), 1, 99), inteiro(x.get('total'), 2, 99)
        v = x.get('valor')
        if (not descricao or numero is None or total is None or numero > total or not e_numero(v)
                or float(v) <= 0 or float(v) > VALOR_MAXIMO):
            raise Erro(f"Parcela inválida: {descricao or 'sem descrição'}.")
        inicio = mes_menos(mes, numero - 1)
        chave = (descricao, total, inicio)
        if chave in chaves:
            raise Erro(f'A compra {descricao} aparece duas vezes na fatura.')
        chaves.add(chave)
        parcelas.append((descricao, ou_nulo(apelido), numero, total, inicio, round(float(v), 2)))

    # assinatura = true: cobrança do mês (id = assinatura já conhecida, null = nova).
    # assinatura = false: "não é assinatura", não volta a ser sugerida.
    recebidas = p.get('assinaturas', [])
    if not isinstance(recebidas, list) or len(recebidas) > ASSINATURAS_POR_FATURA:
        raise Erro('Lista de assinaturas inválida.')
    ids_da_conta = {int(l['id']) for l in db.consultar(con, 'SELECT id FROM assinaturas WHERE conta_id = %s', [conta_id])}
    assinaturas, usados = [], set()
    for a in recebidas:
        a = a if isinstance(a, dict) else {}
        descricao, apelido = texto_curto(a.get('descricao'), 150), texto_curto(a.get('apelido'), 100)
        v, id_ = a.get('valor'), a.get('id')
        if not descricao or not e_numero(v) or float(v) <= 0 or float(v) > VALOR_MAXIMO:
            raise Erro(f"Assinatura inválida: {descricao or 'sem descrição'}.")
        if id_ is not None:
            id_ = inteiro(id_)
            if id_ is None or id_ not in ids_da_conta or id_ in usados:
                raise Erro(f'Assinatura inválida: {descricao}.')
            usados.add(id_)
        assinaturas.append((id_, descricao, ou_nulo(apelido), round(float(v), 2), not vazio(a.get('assinatura'))))

    with con.cursor() as cur:
        if valor is None:
            cur.execute('DELETE FROM lancamentos WHERE conta_id = %s AND mes = %s', [conta_id, mes])
        else:
            cur.execute('INSERT INTO lancamentos (conta_id, mes, valor) VALUES (%s, %s, %s) '
                        'ON DUPLICATE KEY UPDATE valor = VALUES(valor)', [conta_id, mes, round(float(valor), 2)])
        cur.execute('DELETE p FROM parcelas p JOIN parcelamentos pa ON pa.id = p.parcelamento_id '
                    'WHERE pa.conta_id = %s AND p.mes = %s', [conta_id, mes])
        for descricao, apelido, numero, total, inicio, v in parcelas:
            cur.execute('INSERT INTO parcelamentos (conta_id, descricao, total_parcelas, mes_inicio, apelido) '
                        'VALUES (%s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE id = LAST_INSERT_ID(id), apelido = VALUES(apelido)',
                        [conta_id, descricao, total, inicio, apelido])
            cur.execute('INSERT INTO parcelas (parcelamento_id, mes, numero, valor) VALUES (%s, %s, %s, %s)',
                        [cur.lastrowid, mes, numero, v])
        # Compras que ficaram sem nenhuma parcela (fatura reenviada sem elas)
        cur.execute('DELETE pa FROM parcelamentos pa LEFT JOIN parcelas p ON p.parcelamento_id = pa.id '
                    'WHERE pa.conta_id = %s AND p.id IS NULL', [conta_id])
        cur.execute('DELETE ac FROM assinatura_cobrancas ac JOIN assinaturas a ON a.id = ac.assinatura_id '
                    'WHERE a.conta_id = %s AND ac.mes = %s', [conta_id, mes])
        for id_, descricao, apelido, v, e_assinatura in assinaturas:
            if not e_assinatura:
                cur.execute('INSERT IGNORE INTO assinaturas_ignoradas (conta_id, descricao, valor) VALUES (%s, %s, %s)',
                            [conta_id, descricao, v])
                continue
            if id_ is None:
                cur.execute('INSERT INTO assinaturas (conta_id, descricao, apelido) VALUES (%s, %s, %s)', [conta_id, descricao, apelido])
                id_ = cur.lastrowid
            else:
                # Voltar a aparecer na fatura desfaz o cancelamento
                cur.execute('UPDATE assinaturas SET descricao = %s, apelido = %s, cancelada = 0 WHERE id = %s', [descricao, apelido, id_])
            cur.execute('INSERT INTO assinatura_cobrancas (assinatura_id, mes, valor) VALUES (%s, %s, %s)', [id_, mes, v])
            cur.execute('DELETE FROM assinaturas_ignoradas WHERE conta_id = %s AND descricao = %s AND valor = %s',
                        [conta_id, descricao, v])
        # Assinaturas que ficaram sem nenhuma cobrança (fatura desfeita ou reenviada sem elas)
        cur.execute('DELETE a FROM assinaturas a LEFT JOIN assinatura_cobrancas ac ON ac.assinatura_id = a.id '
                    'WHERE a.conta_id = %s AND ac.id IS NULL', [conta_id])
    return {'sucesso': True}


def acao_parcelamentos(con, p):
    linhas = db.consultar(con, """
        SELECT pa.id, pa.conta_id, c.nome AS conta, pa.descricao, pa.apelido, pa.total_parcelas AS total,
               DATE_FORMAT(pa.mes_inicio, '%%Y-%%m') AS mes_inicio, MAX(p.numero) AS ultimo_numero,
               DATE_FORMAT(MAX(p.mes), '%%Y-%%m') AS ultimo_mes,
               (SELECT u.valor FROM parcelas u WHERE u.parcelamento_id = pa.id ORDER BY u.mes DESC LIMIT 1) AS valor
        FROM parcelamentos pa JOIN contas c ON c.id = pa.conta_id JOIN parcelas p ON p.parcelamento_id = pa.id
        WHERE c.username = %s GROUP BY pa.id ORDER BY c.nome, pa.mes_inicio, pa.descricao""", [config.USUARIO])
    return {'hoje': hoje().isoformat(), 'parcelamentos': [{
        'id': int(x['id']), 'contaId': int(x['conta_id']), 'conta': x['conta'], 'descricao': x['descricao'],
        'apelido': x['apelido'], 'total': int(x['total']), 'mesInicio': x['mes_inicio'],
        'ultimoNumero': int(x['ultimo_numero']), 'ultimoMes': x['ultimo_mes'], 'valor': float(x['valor'])} for x in linhas]}


def acao_apelido(con, p):
    with con.cursor() as cur:
        cur.execute('UPDATE parcelamentos pa JOIN contas c ON c.id = pa.conta_id SET pa.apelido = %s '
                    'WHERE pa.id = %s AND c.username = %s', [ou_nulo(texto_curto(p.get('apelido'), 100)), p.get('id') or 0, config.USUARIO])
    return {'sucesso': True}


def acao_assinaturas(con, p):
    """Assinaturas com a última cobrança e o último mês lido de cada cartão."""
    u = config.USUARIO
    lista = db.consultar(con, """
        SELECT a.id, a.conta_id, c.nome AS conta, a.descricao, a.apelido, a.cancelada,
               DATE_FORMAT(MIN(ac.mes), '%%Y-%%m') AS primeiro_mes, DATE_FORMAT(MAX(ac.mes), '%%Y-%%m') AS ultimo_mes,
               COUNT(*) AS cobrancas,
               (SELECT u.valor FROM assinatura_cobrancas u WHERE u.assinatura_id = a.id ORDER BY u.mes DESC LIMIT 1) AS valor,
               (SELECT u.valor FROM assinatura_cobrancas u WHERE u.assinatura_id = a.id ORDER BY u.mes DESC LIMIT 1 OFFSET 1) AS valor_anterior
        FROM assinaturas a JOIN contas c ON c.id = a.conta_id JOIN assinatura_cobrancas ac ON ac.assinatura_id = a.id
        WHERE c.username = %s GROUP BY a.id ORDER BY c.nome, COALESCE(a.apelido, a.descricao)""", [u])
    # Último mês com fatura lida em cada cartão (por assinaturas ou parcelas)
    ultima = {int(f['conta_id']): f['mes'] for f in db.consultar(con, """
        SELECT conta_id, DATE_FORMAT(MAX(mes), '%%Y-%%m') AS mes FROM (
            SELECT a.conta_id, ac.mes FROM assinatura_cobrancas ac JOIN assinaturas a ON a.id = ac.assinatura_id
            UNION ALL
            SELECT pa.conta_id, p.mes FROM parcelas p JOIN parcelamentos pa ON pa.id = p.parcelamento_id
        ) m JOIN contas c ON c.id = m.conta_id WHERE c.username = %s GROUP BY conta_id""", [u])}
    ignoradas = db.consultar(con, 'SELECT i.conta_id, i.descricao, i.valor FROM assinaturas_ignoradas i '
                                  'JOIN contas c ON c.id = i.conta_id WHERE c.username = %s', [u])
    return {
        'hoje': hoje().isoformat(),
        'assinaturas': [{'id': int(a['id']), 'contaId': int(a['conta_id']), 'conta': a['conta'], 'descricao': a['descricao'],
                         'apelido': a['apelido'], 'cancelada': bool(a['cancelada']), 'primeiroMes': a['primeiro_mes'],
                         'ultimoMes': a['ultimo_mes'], 'cobrancas': int(a['cobrancas']), 'valor': float(a['valor']),
                         'valorAnterior': _f(a['valor_anterior']),
                         'ultimaFatura': ultima.get(int(a['conta_id']), a['ultimo_mes'])} for a in lista],
        'ignoradas': [{'contaId': int(i['conta_id']), 'descricao': i['descricao'], 'valor': float(i['valor'])} for i in ignoradas],
    }


def acao_assinatura_apelido(con, p):
    a = assinatura_do_usuario(con, p.get('id'))
    with con.cursor() as cur:
        cur.execute('UPDATE assinaturas SET apelido = %s WHERE id = %s', [ou_nulo(texto_curto(p.get('apelido'), 100)), a['id']])
    return {'sucesso': True}


def acao_assinatura_cancelar(con, p):
    a = assinatura_do_usuario(con, p.get('id'))
    with con.cursor() as cur:
        cur.execute('UPDATE assinaturas SET cancelada = %s WHERE id = %s', [0 if vazio(p.get('cancelada')) else 1, a['id']])
    return {'sucesso': True}


def acao_assinatura_remover(con, p):
    """"Não é assinatura": apaga o histórico e passa a ignorar a descrição com os valores já cobrados."""
    a = assinatura_do_usuario(con, p.get('id'))
    with con.cursor() as cur:
        cur.execute('INSERT IGNORE INTO assinaturas_ignoradas (conta_id, descricao, valor) '
                    'SELECT DISTINCT %s, %s, valor FROM assinatura_cobrancas WHERE assinatura_id = %s',
                    [a['conta_id'], a['descricao'], a['id']])
        cur.execute('DELETE FROM assinaturas WHERE id = %s', [a['id']])
    return {'sucesso': True}


def acao_insights(con, p):
    meses = [l['mes'] for l in db.consultar(con, "SELECT DATE_FORMAT(mes, '%%Y-%%m') AS mes FROM meses_salvos "
                                                 'WHERE username = %s ORDER BY mes', [config.USUARIO])]
    lanc = db.consultar(con, """SELECT DATE_FORMAT(l.mes, '%%Y-%%m') AS mes, c.id AS conta_id, c.nome, c.categoria, l.valor
        FROM lancamentos l JOIN contas c ON c.id = l.conta_id JOIN meses_salvos m ON m.username = c.username AND m.mes = l.mes
        WHERE c.username = %s ORDER BY l.mes, c.nome""", [config.USUARIO])
    return {'meses': meses, 'lancamentos': [{'mes': l['mes'], 'contaId': int(l['conta_id']), 'nome': l['nome'],
                                             'categoria': l['categoria'], 'valor': float(l['valor'])} for l in lanc]}


ACOES = {nome[5:]: f for nome, f in globals().items() if nome.startswith('acao_')}


def criar_blueprint():
    app = Blueprint('contas', __name__, url_prefix='/contas', static_folder='static', static_url_path='/')

    @app.context_processor
    def _versao():
        def versao_contas(nome):
            try:
                return int((Path(app.static_folder) / nome).stat().st_mtime)
            except FileNotFoundError:
                return 0
        return {'versao_contas': versao_contas}

    def pagina(chave):
        caminho, modelo = PAGINAS[chave]
        return lambda: render_template(modelo, pagina='/contas/', pagina_contas=chave, abas_contas=PAGINAS)

    for chave, (caminho, _) in PAGINAS.items():
        app.add_url_rule(caminho[len('/contas'):], f'pagina_{chave}', pagina(chave))

    @app.get('/<nome>.php')
    def antigo(nome):
        if nome == 'index':
            return redirect('/contas/', 301)
        if nome in PAGINAS:
            return redirect(PAGINAS[nome][0], 301)
        return jsonify({'erro': 'Não encontrado.'}), 404

    @app.route('/api/<acao>', methods=['GET', 'POST'])
    def api(acao):
        try:
            pedido = {}
            if request.method == 'POST':
                # Formulários de outros sites não conseguem enviar este tipo de conteúdo
                if not request.is_json:
                    raise Erro('Requisição inválida.', 415)
                pedido = request.get_json(silent=True)
                if not isinstance(pedido, dict):
                    raise Erro('Requisição inválida.')
            if acao in GRAVACAO and request.method != 'POST':
                raise Erro('Método não permitido.', 405)
            if acao not in ACOES:
                raise Erro('Ação inválida.')
            with db.transacao('contas_pessoais') as con:
                try:
                    return jsonify(ACOES[acao](con, pedido))
                except Erro:
                    con.rollback()
                    raise
        except Erro as e:
            return jsonify({'erro': str(e)}), e.codigo
        except Exception:
            log.exception('Contas (%s)', acao)
            return jsonify({'erro': 'Não foi possível concluir a operação. Tente novamente.'}), 500

    return app
