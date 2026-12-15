"""Vendas que ainda precisam passar pelo site: aguardando NF ou prontas para imprimir."""
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from app.etiquetas import config, estado
from app.etiquetas.ml import MLError

NF_PENDENTE = 'nf_pendente'
GERANDO_NF = 'gerando_nf'                    # NF pedida, esperando a SEFAZ autorizar
AGUARDANDO_ETIQUETA = 'aguardando_etiqueta'  # NF autorizada, o ML ainda não liberou a etiqueta
PRONTA = 'pronta'
A_LIBERAR = 'a_liberar'  # o ML segura o envio e já informa o dia em que libera a etiqueta
NOTA_RECUSADA = ('canceled', 'rejected', 'error', 'denied')
IMPRESSA = 'impressa'  # só no lote personalizado: a etiqueta já saiu e vai ser reimpressa
SUBSTATUS = {'invoice_pending': NF_PENDENTE, 'ready_to_print': PRONTA}
MAX_PERSONALIZADO = 100
PAGINA = 50
# Envios nesses estados não voltam a ficar pendentes: não precisa consultar de novo.
FINAIS = {'shipped', 'delivered', 'not_delivered', 'cancelled'}
_finais = set()
# Anúncios que o Faturador aceita (com dados fiscais). Só guarda os positivos: um anúncio
# sem dados fiscais volta a ser consultado até alguém corrigir.
_faturaveis = set()


def _pedidos_pagos(ml, dias):
    """Pedidos pagos nos últimos dias, pela data do pagamento (date_closed): um pedido criado há
    semanas e pago só agora também precisa de NF."""
    desde = (datetime.now(timezone.utc) - timedelta(days=dias)).strftime('%Y-%m-%dT%H:%M:%S.000-00:00')
    offset = 0
    while True:
        r = ml.get('/orders/search', params={
            'seller': ml.uid, 'order.status': 'paid', 'order.date_closed.from': desde,
            'sort': 'date_desc', 'limit': PAGINA, 'offset': offset,
        })
        yield from r['results']
        offset += PAGINA
        if offset >= r['paging']['total']:
            break


def nome_destinatario(envio, pedido):
    nome = ((envio.get('destination') or {}).get('receiver_name') or '').strip()
    if not nome:
        b = pedido.get('buyer') or {}
        nome = f"{b.get('first_name') or ''} {b.get('last_name') or ''}".strip() or b.get('nickname') or ''
    return nome.title()


def _sem_dados_fiscais(ml, item_ids):
    """Dos anúncios informados, os que o ML recusa para NF-e (sem dados fiscais)."""
    a_consultar = [i for i in set(item_ids) if i not in _faturaveis]

    def recusado(item_id):
        try:
            r = ml.get_or_none(f'/can_invoice/items/{item_id}') or {}
        except Exception:  # na dúvida não trava a venda; a emissão mostra o erro
            return False
        if r.get('status') is False:
            return True
        _faturaveis.add(item_id)
        return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        return {i for i, ruim in zip(a_consultar, pool.map(recusado, a_consultar)) if ruim}


def ja_processadas():
    """Vendas que já saíram com etiqueta em algum lote do histórico. O ML às vezes demora
    para marcar o envio como impresso, e elas não devem voltar para a lista nesse meio-tempo."""
    ids = set()
    if config.OUTPUT_DIR.exists():
        for pasta in config.OUTPUT_DIR.iterdir():
            r = estado.ler_json(pasta / 'resultado.json') or {}
            if r.get('cancelado'):  # lote cancelado: as vendas voltam para a lista
                continue
            ids.update(str(v['venda']) for v in r.get('vendas') or [])
    return ids


def listar(ml, dias=None):
    """Lista as vendas aguardando NF (invoice_pending) ou prontas para imprimir (ready_to_print),
    menos as que já foram processadas."""
    processadas = ja_processadas()
    por_envio = {}
    for pedido in _pedidos_pagos(ml, dias or config.DIAS_BUSCA):
        envio_id = (pedido.get('shipping') or {}).get('id')
        if envio_id:
            por_envio.setdefault(envio_id, []).append(pedido)

    a_consultar = [i for i in por_envio if i not in _finais]
    with ThreadPoolExecutor(max_workers=8) as pool:
        envios = dict(zip(a_consultar, pool.map(ml.envio, a_consultar)))
    for envio_id, e in envios.items():
        if e.get('status') in FINAIS:
            _finais.add(envio_id)

    vendas = []
    for envio_id, pedidos in por_envio.items():
        if envio_id in _finais:
            continue
        e = envios[envio_id]
        if e.get('status') == 'pending' and e.get('substatus') == 'buffered' and libera_em(e):
            situacao = A_LIBERAR  # em fabricação ou sem data ficam de fora
        elif e.get('status') == 'ready_to_ship':
            situacao = SUBSTATUS.get(e.get('substatus'))
        else:
            situacao = None
        if not situacao:
            continue
        if (e.get('logistic') or {}).get('type') == 'fulfillment':
            continue
        p0 = pedidos[0]
        if str(p0.get('pack_id') or p0['id']) in processadas:
            continue
        vendas.append(_montar(pedidos, envio_id, e, situacao))
    _marcar_nf(ml, vendas)
    _marcar_fiscais(ml, vendas)
    vendas.sort(key=lambda v: v['data'])
    return vendas


def libera_em(e):
    """Dia (AAAA-MM-DD) em que o ML libera a etiqueta de um envio segurado, se ele informa."""
    data = ((e.get('lead_time') or {}).get('buffering') or {}).get('date')
    return data[:10] if data else None


def _montar(pedidos, envio_id, e, situacao):
    p0 = pedidos[0]
    entrega = ((e.get('lead_time') or {}).get('estimated_delivery_time') or {}).get('date')
    return {
        'libera_em': libera_em(e) if situacao == A_LIBERAR else None,
        'venda': p0.get('pack_id') or p0['id'],
        'pedidos': [p['id'] for p in pedidos],
        'envio_id': envio_id,
        'situacao': situacao,
        'data': p0['date_created'],
        'entrega': entrega,
        'comprador': nome_destinatario(e, p0),
        'apelido': (p0.get('buyer') or {}).get('nickname'),
        'total': round(sum(p.get('total_amount') or 0 for p in pedidos), 2),
        'b2b': any('b2b' in (p.get('tags') or []) for p in pedidos),
        'itens': [
            {
                'item_id': it['item']['id'],
                'sku': it['item'].get('seller_sku') or '',
                'titulo': it['item'].get('title'),
                'qtd': it['quantity'],
            }
            for p in pedidos for it in p['order_items']
        ],
    }


def _situacao_nf(ml, v):
    """Envio ainda em invoice_pending: separa quem não tem NF, quem tem NF em autorização e quem
    já tem NF autorizada esperando o ML liberar a etiqueta."""
    try:
        for oid in v['pedidos']:
            nota = ml.get_or_none(f'/users/{ml.uid}/invoices/orders/{oid}')
            if nota and nota.get('status') not in NOTA_RECUSADA:
                return AGUARDANDO_ETIQUETA if nota.get('status') == 'authorized' else GERANDO_NF
    except MLError:  # na dúvida fica como aguardando NF; o processamento confere de novo
        pass
    return NF_PENDENTE


def _marcar_nf(ml, vendas):
    pend = [v for v in vendas if v['situacao'] == NF_PENDENTE]
    with ThreadPoolExecutor(max_workers=8) as pool:
        for v, situacao in zip(pend, pool.map(lambda v: _situacao_nf(ml, v), pend)):
            v['situacao'] = situacao


def _marcar_fiscais(ml, vendas):
    pend_nf = [v for v in vendas if v['situacao'] == NF_PENDENTE]
    ruins = _sem_dados_fiscais(ml, [it['item_id'] for v in pend_nf for it in v['itens']])
    for v in vendas:
        v['sem_dados_fiscais'] = v['situacao'] == NF_PENDENTE and any(it['item_id'] in ruins for it in v['itens'])


def codigos(texto):
    """Códigos de venda num texto colado (separados por vírgula, espaço ou linha; aceita o # do painel)."""
    return list(dict.fromkeys(re.findall(r'\d+', str(texto or ''))))


def _pedidos_do_codigo(ml, codigo):
    """Pedidos de uma venda pelo código do pacote ou de um dos pedidos. None se não existir nesta conta."""
    pack = ml.get_or_none(f'/packs/{codigo}')
    if pack and pack.get('orders'):
        return [ml.get(f'/orders/{o["id"]}') for o in pack['orders']]
    pedido = ml.get_or_none(f'/orders/{codigo}')
    if not pedido:
        return None
    if pedido.get('pack_id') and str(pedido['pack_id']) != str(codigo):
        return _pedidos_do_codigo(ml, pedido['pack_id'])
    return [pedido]


ENVIO_FORA = {'shipped': 'já foi enviada', 'delivered': 'já foi entregue', 'not_delivered': 'não foi entregue',
              'cancelled': 'teve o envio cancelado', 'pending': 'ainda não tem envio liberado',
              'handling': 'ainda não tem envio liberado'}


def _buscar_um(ml, codigo):
    """(venda, None) ou (None, motivo)."""
    try:
        return _buscar_um_ml(ml, codigo)
    except MLError as err:
        if err.status in (400, 403, 404):  # código de outra conta ou que não é venda
            return None, 'Venda não encontrada nesta conta.'
        return None, f'Não consegui consultar no ML ({err.status}).'


def _buscar_um_ml(ml, codigo):
    pedidos = _pedidos_do_codigo(ml, codigo)
    if not pedidos:
        return None, 'Venda não encontrada nesta conta.'
    if any(p.get('status') != 'paid' for p in pedidos):
        return None, f"Venda {pedidos[0].get('status')}: não dá para emitir nem imprimir."
    envio_id = (pedidos[0].get('shipping') or {}).get('id')
    if not envio_id:
        return None, 'Venda sem envio pelo Mercado Envios.'
    e = ml.envio(envio_id)
    if (e.get('logistic') or {}).get('type') == 'fulfillment':
        return None, 'Venda do Full: a etiqueta é do Mercado Livre.'
    sub = e.get('substatus')
    situacao = SUBSTATUS.get(sub) or (IMPRESSA if sub == 'printed' else None)
    if e.get('status') != 'ready_to_ship' or not situacao:
        motivo = ENVIO_FORA.get(e.get('status'), f"está com o envio em {e.get('status')}/{sub}")
        return None, f'A venda {motivo}: a etiqueta não está disponível.'
    return _montar(pedidos, envio_id, e, situacao), None


def buscar(ml, codigos_):
    """Vendas pelos códigos, para um lote montado à mão: entram também as que já têm NF e as já
    impressas (a etiqueta é reimpressa). Devolve (vendas, problemas) na ordem em que vieram."""
    codigos_ = codigos_[:MAX_PERSONALIZADO]
    with ThreadPoolExecutor(max_workers=8) as pool:
        resultados = list(pool.map(lambda c: _buscar_um(ml, c), codigos_))
    vendas, problemas, vistas = [], [], set()
    for codigo, (v, motivo) in zip(codigos_, resultados):
        if motivo:
            problemas.append({'codigo': codigo, 'erro': motivo})
        elif v['envio_id'] not in vistas:  # pacote e pedido do mesmo pacote: entra uma vez
            vistas.add(v['envio_id'])
            vendas.append(v)
    _marcar_nf(ml, vendas)
    _marcar_fiscais(ml, vendas)
    return vendas, problemas
