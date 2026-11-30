"""Cópia dos pedidos do Mercado Livre no banco ml_vendas.

Banco vazio: carga a partir de VENDAS_INICIO. Depois: só o que mudou no ML desde a última cópia
(order.date_last_updated), o que traz as vendas novas e as antigas que foram canceladas ou mudaram.
Usa a mesma trava do MySQL (GET_LOCK) do antigo sync.php: duas cópias nunca rodam juntas.
"""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app import db

FUSO = ZoneInfo('America/Sao_Paulo')
POR_PAGINA = 51      # máximo aceito pelo /orders/search
FOLGA_MINUTOS = 60   # reler um pouco antes da última atualização guardada não custa nada (upsert)
TRAVA = 'ml_vendas_sync'


class EmAndamento(Exception):
    pass


def data_local(iso):
    return datetime.fromisoformat(iso).astimezone(FUSO).strftime('%Y-%m-%d %H:%M:%S')


def data_utc(iso):
    return datetime.fromisoformat(iso).astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def logisticas(ml, envios):
    """Pedidos antigos (antes de 2026-07) vêm sem stock.node_id: aí o Full sai do envio. {envio: logistic.type}"""
    def um(envio):
        e = ml.get(f'/shipments/{envio}', headers={'x-format-new': 'true'})
        return envio, (e.get('logistic') or {}).get('type') or e.get('logistic_type')
    with ThreadPoolExecutor(max_workers=8) as ex:
        return dict(ex.map(um, list(dict.fromkeys(envios))))


def gravar_pedido(con, p, vendedor, logistica_envio):
    """Grava o pedido e os itens. Devolve 1 = novo, 2 = já existia e mudou, 0 = igual ao que estava guardado."""
    itens = []
    for i, it in enumerate(p.get('order_items') or [], 1):
        node = (it.get('stock') or {}).get('node_id')
        item = it.get('item') or {}
        itens.append([p['id'], i, str(item.get('seller_sku') or ''), item['id'], item.get('variation_id'),
                      str(item.get('title') or '')[:255], int(it['quantity']), it['unit_price'], it.get('sale_fee'),
                      it.get('listing_type_id'), node, 1 if node is not None and vendedor not in node else 0])
    sem_node = not any(x[10] for x in itens)
    full = logistica_envio == 'fulfillment' if sem_node else any(x[11] == 1 for x in itens)
    with con.cursor() as cur:
        mudou = cur.execute(
            'INSERT INTO pedidos (id, pack_id, data_venda, status, total, comprador_id, logistica, ml_atualizado, bruto) '
            'VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) '
            'ON DUPLICATE KEY UPDATE pack_id = VALUES(pack_id), data_venda = VALUES(data_venda), status = VALUES(status), '
            'total = VALUES(total), comprador_id = VALUES(comprador_id), logistica = VALUES(logistica), '
            'ml_atualizado = VALUES(ml_atualizado), bruto = VALUES(bruto)',
            [p['id'], p.get('pack_id'), data_local(p['date_created']), p['status'], p.get('total_amount') or 0,
             (p.get('buyer') or {}).get('id'), 'full' if full else 'normal',
             data_utc(p.get('date_last_updated') or p.get('last_updated') or p['date_created']),
             json.dumps(p, ensure_ascii=False)])
        # MySQL conta 1 linha afetada para insert, 2 para update que mudou algo e 0 quando nada mudou
        if mudou == 0:
            return 0
        cur.execute('DELETE FROM itens WHERE pedido_id = %s', [p['id']])
        cur.executemany('INSERT INTO itens (pedido_id, seq, sku, anuncio, variacao, titulo, qtd, preco, comissao, '
                        'tipo_anuncio, node_id, do_full) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)', itens)
    return 1 if mudou == 1 else 2


def envios_sem_node(ml, con, pedidos, reaproveitar):
    """Logística dos pedidos sem stock.node_id. Quem já está no banco reaproveita o que foi gravado."""
    alvo = {}
    for p in pedidos:
        tem_node = any((it.get('stock') or {}).get('node_id') for it in p.get('order_items') or [])
        if not tem_node and (p.get('shipping') or {}).get('id'):
            alvo[p['id']] = p['shipping']['id']
    if not alvo or not reaproveitar:
        return logisticas(ml, alvo.values())
    tipos = {}
    marcas = ','.join(['%s'] * len(alvo))
    for linha in db.consultar(con, f'SELECT id, logistica FROM pedidos WHERE id IN ({marcas})', list(alvo)):
        tipos[alvo[linha['id']]] = 'fulfillment' if linha['logistica'] == 'full' else 'normal'
        del alvo[linha['id']]
    return {**tipos, **logisticas(ml, alvo.values())}


def sincronizar(ml, con, carga=False):
    """Copia os pedidos. carga=True refaz tudo desde VENDAS_INICIO (por cima, sem apagar nada). con em autocommit."""
    if not db.um(con, 'SELECT GET_LOCK(%s, 0) AS ok', [TRAVA])['ok']:
        raise EmAndamento('Já existe uma atualização em andamento.')
    try:
        return _sincronizar(ml, con, carga)
    finally:
        db.um(con, 'SELECT RELEASE_LOCK(%s) AS ok', [TRAVA])


def _sincronizar(ml, con, carga):
    inicio = time.monotonic()
    ultima = db.um(con, 'SELECT MAX(ml_atualizado) AS m FROM pedidos')['m']
    if ultima and not carga:
        modo = 'atualizacao'
        desde = (ultima - timedelta(minutes=FOLGA_MINUTOS)).strftime('%Y-%m-%dT%H:%M:%S.000-00:00')
        filtro = {'order.date_last_updated.from': desde}
    else:
        modo = 'carga'
        desde = os.environ.get('VENDAS_INICIO') or '2025-12-01T00:00:00.000-03:00'
        filtro = {'order.date_created.from': desde}
    with con.cursor() as cur:
        cur.execute('INSERT INTO sincronizacoes (modo, desde) VALUES (%s, %s)', [modo, desde])
        sinc = cur.lastrowid

    # lidos = pedidos que vieram do ML (a folga relê alguns já guardados); novos e alterados = o que mudou de fato
    lidos = novos = alterados = 0
    try:
        vendedor = str(ml.uid)
        offset = 0
        while True:
            # Ordem crescente: vendas que chegam durante a cópia entram no fim e não deslocam as páginas
            r = ml.get('/orders/search', {**filtro, 'seller': vendedor, 'sort': 'date_asc', 'limit': POR_PAGINA,
                                          'offset': offset})
            envios = envios_sem_node(ml, con, r.get('results') or [], modo == 'atualizacao')
            con.begin()
            for pedido in r.get('results') or []:
                envio = (pedido.get('shipping') or {}).get('id')
                res = gravar_pedido(con, pedido, vendedor, envios.get(envio) if envio else None)
                lidos += 1
                novos += res == 1
                alterados += res == 2
            con.commit()
            offset += POR_PAGINA
            if offset >= ((r.get('paging') or {}).get('total') or 0):
                break
    except BaseException as e:
        con.rollback()
        with con.cursor() as cur:
            cur.execute('UPDATE sincronizacoes SET fim = NOW(), pedidos = %s, novos = %s, alterados = %s, erro = %s '
                        'WHERE id = %s', [lidos, novos, alterados, str(e)[:500], sinc])
        raise
    with con.cursor() as cur:
        cur.execute('UPDATE sincronizacoes SET fim = NOW(), pedidos = %s, novos = %s, alterados = %s WHERE id = %s',
                    [lidos, novos, alterados, sinc])
    return {'modo': modo, 'desde': desde, 'lidos': lidos, 'novos': novos, 'alterados': alterados,
            'segundos': round(time.monotonic() - inicio, 1)}
