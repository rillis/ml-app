"""Anúncios que já venderam e não existem mais no ML (encerrados ou apagados), com os anúncios de hoje do mesmo SKU.

A busca de anúncios do vendedor só devolve os que existem: o que vendeu e não está nela foi encerrado.
Roda uma vez por dia, junto com a cópia dos pedidos; forcar=True refaz na hora (botão "Conferir agora").
"""
import json
import time
import urllib.parse
from datetime import datetime
from zoneinfo import ZoneInfo

from app import db

FUSO = ZoneInfo('America/Sao_Paulo')


def resumo(equivalentes):
    """O que importa na comparação: quais anúncios, tipo, Full e status (o título pode mudar sem importar)."""
    return sorted(([e['id'], e['tipo'], bool(e['full']), e['status']] for e in equivalentes), key=json.dumps)


def sincronizar(ml, con, vendedor, forcar=False):
    """Refaz a tabela anuncios_extintos. con em autocommit."""
    ultima = db.um(con, 'SELECT MAX(verificado) AS m FROM anuncios_extintos')['m']
    if not forcar and ultima and ultima.date() == datetime.now(FUSO).date():
        return {'pulado': 'já verificado hoje'}
    inicio = time.monotonic()

    # Todos os anúncios que existem hoje (scan: sem o limite de 1000 do offset)
    existem = set()
    params = {'search_type': 'scan', 'limit': 100}
    while True:
        r = ml.get(f'/users/{vendedor}/items/search', params)
        existem.update(r.get('results') or [])
        params['scroll_id'] = r.get('scroll_id')
        if not r.get('results') or not params['scroll_id']:
            break
    if not existem:
        raise RuntimeError('A busca de anúncios do ML voltou vazia')

    vendidos = db.consultar(con, 'SELECT DISTINCT anuncio, sku FROM itens')
    extintos = [v for v in vendidos if v['anuncio'] not in existem]

    # Anúncios de hoje com o mesmo SKU (o seller_sku acha também o SKU das variações)
    skus = list(dict.fromkeys(e['sku'] for e in extintos if e['sku']))
    buscas = ml.get_varios({s: f'/users/{vendedor}/items/search?' + urllib.parse.urlencode({'seller_sku': s}) for s in skus})
    ids = list(dict.fromkeys(i for b in buscas.values() for i in (b or {}).get('results') or []))
    itens = ml.get_varios({i: f'/items/{i}' for i in ids}) if ids else {}

    # Como estava antes, para contar o que mudou
    antes = {f"{a['anuncio']}|{a['sku']}": json.loads(a['equivalentes'])
             for a in db.consultar(con, 'SELECT anuncio, sku, equivalentes FROM anuncios_extintos')}
    novos = alterados = 0

    con.begin()
    try:
        with con.cursor() as cur:
            cur.execute('DELETE FROM anuncios_extintos')
            for e in extintos:
                equivalentes = []
                for i in ((buscas.get(e['sku']) or {}).get('results') or []) if e['sku'] else []:
                    it = itens.get(i)
                    if not it:
                        continue
                    equivalentes.append({
                        'id': i, 'tipo': it.get('listing_type_id'),
                        'full': (it.get('shipping') or {}).get('logistic_type') == 'fulfillment',
                        'status': it.get('status'), 'titulo': str(it.get('title') or '')[:255],
                    })
                chave = f"{e['anuncio']}|{e['sku']}"
                if chave not in antes:
                    novos += 1
                elif resumo(antes[chave]) != resumo(equivalentes):
                    alterados += 1
                antes.pop(chave, None)
                cur.execute('INSERT INTO anuncios_extintos (anuncio, sku, equivalentes) VALUES (%s, %s, %s)',
                            [e['anuncio'], e['sku'], json.dumps(equivalentes, ensure_ascii=False)])
        con.commit()
    except BaseException:
        con.rollback()
        raise
    return {'extintos': len(extintos), 'novos': novos, 'alterados': alterados, 'voltaram': len(antes),
            'existem': len(existem), 'segundos': round(time.monotonic() - inicio, 1)}
