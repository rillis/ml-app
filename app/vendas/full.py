"""Anúncios no Full e o estoque de cada um no ML (tabelas full_anuncios e full_estoque_dia).

No fim grava os avisos de estoque e confere o lote do preço antigo (app/full/lote.py).

Roda junto com a cópia dos pedidos. O que já foi enviado e ainda não foi recebido pelo ML não aparece na API.
"""
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from app import db
from app.full import lote

FUSO = ZoneInfo('America/Sao_Paulo')


def sku_de(atributos, campo_livre):
    for a in atributos or []:
        if a.get('id') == 'SELLER_SKU' and a.get('value_name'):
            return a['value_name']
    return str(campo_livre or '')


def juntar(linhas, inv, linha):
    """Anúncios diferentes (ex.: Clássico e Premium) podem dividir o mesmo estoque: junta pelo inventory_id,
    guardando os dados de cada anúncio em 'anuncios'. Fica ativo se algum estiver ativo; título e SKU do primeiro ativo."""
    linha['anuncios'] = [{'id': linha['anuncio'], 'variacao': linha['variacao'], 'sku': linha['sku'],
                          'titulo': linha['titulo'], 'status': linha['status'], 'sub_status': linha['sub_status'],
                          'preco': linha.get('preco')}]
    if inv not in linhas:
        linhas[inv] = linha
        return
    atual = linhas[inv]
    atual['anuncios'].append(linha['anuncios'][0])
    if atual['status'] != 'active' and linha['status'] == 'active':
        anuncios = atual['anuncios']
        linhas[inv] = {**linha, 'anuncios': anuncios}


def sincronizar(ml, con, vendedor):
    """Atualiza os anúncios Full e o estoque de cada um. con em autocommit."""
    inicio = time.monotonic()

    # Todos os anúncios Full (ativos e pausados)
    ids, offset = [], 0
    while True:
        r = ml.get(f'/users/{vendedor}/items/search', {'logistic_type': 'fulfillment', 'limit': 50, 'offset': offset})
        ids += r.get('results') or []
        offset += 50
        if offset >= ((r.get('paging') or {}).get('total') or 0):
            break

    # Detalhes de cada anúncio (o /items?ids= em lote foi descontinuado); cada variação tem o próprio estoque
    linhas = {}
    for it in ml.get_varios({i: f'/items/{i}' for i in ids}).values():
        if not it or not it.get('id'):
            continue
        base = {'anuncio': it['id'], 'titulo': str(it.get('title') or '')[:255], 'status': it.get('status'),
                'sub_status': ','.join(it.get('sub_status') or []) or None, 'preco': it.get('price')}
        if it.get('variations'):
            for v in it['variations']:
                if not v.get('inventory_id'):
                    continue
                juntar(linhas, v['inventory_id'], {
                    **base, 'variacao': v['id'], 'preco': v.get('price', base['preco']),
                    'sku': sku_de(v.get('attributes'), v.get('seller_custom_field'))
                    or sku_de(it.get('attributes'), it.get('seller_custom_field')),
                })
        elif it.get('inventory_id'):
            juntar(linhas, it['inventory_id'], {**base, 'variacao': None,
                                                'sku': sku_de(it.get('attributes'), it.get('seller_custom_field'))})

    estoques = ml.get_varios({inv: f'/inventories/{inv}/stock/fulfillment' for inv in linhas})
    hoje = datetime.now(FUSO).date()
    momento = lote.agora()
    # Leitura anterior, para os avisos de entrada e de estoque zerado
    anteriores = {a['inventory_id']: a for a in db.consultar(
        con, 'SELECT inventory_id, disponivel, indisponivel, lido_em FROM full_anuncios')}
    numeros = {inv: (int((estoques.get(inv) or {}).get('available_quantity') or 0),
                     int((estoques.get(inv) or {}).get('not_available_quantity') or 0)) for inv in linhas}
    lidos = [a['lido_em'] for a in anteriores.values() if a['lido_em']]
    avisos = lote.avisos_de_estoque(anteriores, linhas, numeros, lote.vendas_desde(con, min(lidos) if lidos else None), momento)
    con.begin()
    try:
        with con.cursor() as cur:
            for inv, l in linhas.items():
                e = estoques.get(inv) or {}
                disponivel, indisponivel = numeros[inv]
                cur.execute(
                    'INSERT INTO full_anuncios (inventory_id, anuncio, variacao, anuncios, sku, titulo, status, sub_status, '
                    'disponivel, indisponivel, indisponivel_detalhe, lido_em) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) '
                    'ON DUPLICATE KEY UPDATE anuncio = VALUES(anuncio), variacao = VALUES(variacao), anuncios = VALUES(anuncios), '
                    'sku = VALUES(sku), titulo = VALUES(titulo), status = VALUES(status), sub_status = VALUES(sub_status), '
                    'disponivel = VALUES(disponivel), indisponivel = VALUES(indisponivel), '
                    'indisponivel_detalhe = VALUES(indisponivel_detalhe), lido_em = VALUES(lido_em)',
                    [inv, l['anuncio'], l['variacao'], json.dumps(l['anuncios'], ensure_ascii=False), l['sku'], l['titulo'],
                     l['status'], l['sub_status'], disponivel, indisponivel,
                     json.dumps(e.get('not_available_detail') or [], ensure_ascii=False), momento])
                cur.execute('INSERT INTO full_estoque_dia (dia, inventory_id, disponivel, indisponivel) VALUES (%s, %s, %s, %s) '
                            'ON DUPLICATE KEY UPDATE disponivel = VALUES(disponivel), indisponivel = VALUES(indisponivel)',
                            [hoje, inv, disponivel, indisponivel])
            # Anúncio que saiu do Full deixa de aparecer na aba (a foto diária fica)
            if linhas:
                marcas = ','.join(['%s'] * len(linhas))
                cur.execute(f'DELETE FROM full_anuncios WHERE inventory_id NOT IN ({marcas})', list(linhas))
            lote.gravar_avisos(con, avisos)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    resultado = {'anuncios': len(linhas), 'avisos': len(avisos)}
    try:
        resultado['lote_antigo'] = lote.conferir(con)
    except Exception as e:  # o estoque já foi gravado: a falha no lote antigo não desfaz
        lote.log.exception('Falha no lote do preço antigo')
        resultado['lote_antigo'] = {'erro': str(e)}
    resultado['segundos'] = round(time.monotonic() - inicio, 1)
    return resultado
