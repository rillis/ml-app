"""Blocos da Dash que vêm do banco (leves, a tela pede a cada 30 s): vendas do dia, eventos do webhook dos
últimos 2 dias, boletos dos próximos 15 dias, horário de expediente e o sinal de evento novo.

Tudo sai como dado puro; o HTML é montado no navegador com textContent (texto de comprador).
"""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app import db
from app.boletos import regras

FUSO = ZoneInfo('America/Sao_Paulo')


def _iso(data):
    """post_time do ml-jrf é gravado na hora local."""
    return data.replace(tzinfo=FUSO).isoformat()


def itens_texto(itens):
    """"['1x ABC-001', '2x ABC-002']" -> "1x ABC-001 + 2x ABC-002"."""
    achados = re.findall(r"'([^']*)'", str(itens or ''))
    return ' + '.join(achados or [str(itens or '').strip('[]')])


def cancelados(con):
    return [str(l['order_id']) for l in db.consultar(con, """SELECT DISTINCT order_id FROM post_purchase
        WHERE type LIKE 'Cancelamento%%' AND post_time >= CURDATE() - INTERVAL 3 DAY""", [])]


def eventos(con):
    canc = set(cancelados(con))
    linhas = db.consultar(con, """
        SELECT 'venda' AS fonte, id, post_time, res_id, order_type AS sub, items AS a, total_value AS b, NULL AS c FROM orders_v2
            WHERE post_time >= CURDATE() - INTERVAL 1 DAY
        UNION ALL
        SELECT 'pergunta', id, post_time, res_id, sku, item_id, content, NULL FROM questions
            WHERE post_time >= CURDATE() - INTERVAL 1 DAY
        UNION ALL
        SELECT 'mensagem', id, post_time, res_id, NULL, user, message, NULL FROM messages
            WHERE post_time >= CURDATE() - INTERVAL 1 DAY
        UNION ALL
        SELECT 'reclamacao', id, post_time, res_id, NULL, order_id, type, reason FROM post_purchase
            WHERE post_time >= CURDATE() - INTERVAL 1 DAY
        ORDER BY post_time DESC, id DESC""")
    saida = []
    for l in linhas:
        e = {'fonte': l['fonte'], 'quando': _iso(l['post_time'])}
        if l['fonte'] == 'venda':
            pedido = str(l['res_id']).replace('/orders/', '')
            e.update(titulo=itens_texto(l['a']), valor=float(l['b']), tipo=l['sub'],  # venda, venda_full, venda_mute
                     pedido=pedido, cancelado=pedido in canc,
                     link=f'https://www.mercadolivre.com.br/vendas/{pedido}/detalhe')
        elif l['fonte'] == 'pergunta':
            e.update(titulo=l['b'], sku=l['sub'], item_id=l['a'], pergunta=int(re.sub(r'\D', '', str(l['res_id'])) or 0),
                     link='https://www.mercadolivre.com.br/perguntas/vendedor?status=unanswered')
        elif l['fonte'] == 'mensagem':
            e.update(titulo=l['b'], autor=l['a'], pedido=l['res_id'],
                     link=f"https://www.mercadolivre.com.br/vendas/novo/mensagens/{l['res_id']}")
        else:
            tipo = re.sub(r'^Cancelamento da compra por parte do comprador\.?', 'Cancelada pelo comprador', str(l['b']))
            e.update(titulo=f"{tipo} · {l['c']}".strip(' ·'), pedido=l['a'],
                     link=f"https://www.mercadolivre.com.br/vendas/{l['a']}/detalhe")
        saida.append(e)
    return saida


def kpis(con, agora=None):
    """Vendas de hoje e de ontem até a mesma hora (sem as canceladas)."""
    canc = cancelados(con)
    fora = (" AND REPLACE(res_id, '/orders/', '') NOT IN (" + ','.join(['%s'] * len(canc)) + ')') if canc else ''
    sql = ("SELECT COUNT(*) n, COALESCE(SUM(total_value), 0) total, COALESCE(SUM(order_type = 'venda_full'), 0) full "
           'FROM orders_v2 WHERE post_time >= %s AND post_time < %s' + fora)
    agora = (agora or datetime.now(FUSO)).replace(tzinfo=None, microsecond=0)
    hoje = agora.replace(hour=0, minute=0, second=0)
    f = lambda d: d.strftime('%Y-%m-%d %H:%M:%S')  # noqa: E731
    h = db.um(con, sql, [f(hoje), f(agora + timedelta(minutes=1)), *canc])
    o = db.um(con, sql, [f(hoje - timedelta(days=1)), f(agora - timedelta(days=1)), *canc])
    return {'hoje': {'n': int(h['n']), 'total': float(h['total']), 'full': int(h['full'])},
            'ontem': {'n': int(o['n']), 'total': float(o['total'])}}


def boletos(con):
    """Boletos em aberto dos próximos 15 dias (e os vencidos), com o nível de alerta."""
    feriados = regras.feriados(con)
    dia = regras.hoje()
    saida = []
    for b in db.consultar(con, 'SELECT data_vencimento, descricao, valor, agendado FROM ml_boletos.boletos '
                               'WHERE pago = 0 AND deleted_at IS NULL'):
        real = regras.vencimento_real(b['data_vencimento'], feriados)
        dias = regras.dias_ate(real, dia)
        if dias > 15:
            continue
        saida.append({'descricao': b['descricao'], 'valor': float(b['valor']), 'vence': real.isoformat(), 'dias': dias,
                      'prazo': regras.prazo_texto(dias), 'agendado': bool(b['agendado']),
                      'nivel': regras.nivel(False, bool(b['agendado']), dias)})
    return sorted(saida, key=lambda b: b['vence'])


def expediente(con, agora=None):
    """Horário de cobrar etiquetas: dia útil (sem fim de semana nem feriado) antes das 18h."""
    agora = agora or datetime.now(FUSO)
    if agora.isoweekday() >= 6 or agora.hour >= 18:
        return False
    return not db.um(con, 'SELECT 1 AS f FROM ml_boletos.feriados WHERE data = %s', [agora.date()])


def sinal(con):
    """Quando muda, a tela pede os blocos do ML na hora (pergunta, reclamação ou venda nova pelo webhook)."""
    l = db.um(con, """SELECT (SELECT COALESCE(MAX(id), 0) FROM questions) AS q,
        (SELECT COALESCE(MAX(id), 0) FROM post_purchase) AS p, (SELECT COALESCE(MAX(id), 0) FROM orders_v2) AS o""")
    return f"{l['q']}-{l['p']}-{l['o']}"
