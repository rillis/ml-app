"""Blocos da Dash que consultam o Mercado Livre: perguntas sem resposta, reclamações abertas, o resumo das Etiquetas
e as férias da conta padrão (com as vendas esperando o prazo de disponibilidade).

O resultado fica em cache (data/dash-ml.json) por 100 s, para várias abas abertas não multiplicarem as chamadas.
Cada bloco falha sozinho: um erro nas reclamações não apaga as perguntas da tela.
"""
import fcntl
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app import config
from app.ml import MLClient

FUSO = ZoneInfo('America/Sao_Paulo')
CACHE = config.DADOS / 'dash-ml.json'
CACHE_SEGUNDOS = 100  # a tela pede a cada 2 min
PRAZO_SEGUNDOS = 900  # contagem das vendas com prazo: varre os pedidos desde o início das férias, então vai mais devagar
log = logging.getLogger('dash')

DEVOLUCAO = {
    'pending': 'devolução pendente', 'label_generated': 'etiqueta de devolução gerada',
    'ready_to_ship': 'devolução pronta para envio', 'shipped': 'devolução a caminho', 'delivered': 'devolução entregue',
    'not_delivered': 'devolução não entregue', 'cancelled': 'devolução cancelada', 'expired': 'devolução expirada',
    'failed': 'devolução falhou', 'closed': 'devolução encerrada',
}
ACOES = {
    'send_message_to_complainant': 'Responder ao comprador', 'send_message_to_mediator': 'Responder ao mediador',
    'refund': 'Devolver o dinheiro', 'allow_return': 'Autorizar devolução', 'allow_partial_refund': 'Oferecer reembolso parcial',
    'open_dispute': 'Pedir mediação', 'send_potential_shipping': 'Informar envio',
    'add_shipping_evidence': 'Enviar comprovante de envio', 'send_tracking_number': 'Informar rastreio',
    'return_review_ok': 'Revisar devolução (ok)', 'return_review_fail': 'Revisar devolução (problema)',
}

_ml = None


def _cliente():
    global _ml
    if _ml is None:
        _ml = MLClient()
    return _ml


def item(ml, id_, memoria):
    """Anúncio resumido (título, SKU, preço, estoque). Guardado entre as rodadas do cache por 1 h."""
    if id_ in memoria and memoria[id_]['quando'] > time.time() - 3600:
        return memoria[id_]
    it = ml.get(f'/items/{id_}', {'include_attributes': 'all'})
    sku = it.get('seller_custom_field')
    for a in it.get('attributes') or []:
        if a.get('id') == 'SELLER_SKU' and a.get('value_name'):
            sku = a['value_name']
    memoria[id_] = {
        'quando': int(time.time()), 'titulo': it.get('title') or id_, 'sku': sku, 'preco': it.get('price'),
        'estoque': it.get('available_quantity'), 'status': it.get('status'),
        'full': (it.get('shipping') or {}).get('logistic_type') == 'fulfillment',
        'foto': it.get('thumbnail'), 'link': it.get('permalink'),
    }
    return memoria[id_]


def perguntas(ml, itens):
    r = ml.get('/questions/search', {'seller_id': ml.uid, 'status': 'UNANSWERED', 'api_version': 4,
                                     'sort_fields': 'date_created', 'sort_types': 'ASC', 'limit': 50})
    lista = []
    for q in r.get('questions') or []:
        it = item(ml, q['item_id'], itens)
        lista.append({'id': q['id'], 'texto': q.get('text') or '', 'data': q['date_created'], 'item_id': q['item_id'],
                      'comprador': (q.get('from') or {}).get('id'), 'item': {k: v for k, v in it.items() if k != 'quando'}})
    return {'total': int(r.get('total') if r.get('total') is not None else len(lista)), 'lista': lista}


def reclamacoes(ml, motivos, pedidos):
    vendedor = str(ml.uid)
    r = ml.get('/post-purchase/v1/claims/search', {'status': 'opened', 'limit': 50})
    lista = []
    for c in r.get('data') or []:
        eu = None
        for p in c.get('players') or []:
            if str(p.get('user_id') or '') == vendedor:
                eu = p
        acoes, acoes_reais, prazo, obrigatoria = [], [], None, False
        for a in (eu or {}).get('available_actions') or []:
            acoes.append(ACOES.get(a['action'], a['action']))
            obrigatoria = obrigatoria or bool(a.get('mandatory'))
            if a.get('due_date') and (prazo is None or a['due_date'] < prazo):
                prazo = a['due_date']
            # Mensagem é opcional; no Full quem revisa a devolução é o depósito do ML
            if not (a['action'].startswith('send_message_to_')
                    or (c.get('fulfilled') and a['action'].startswith('return_review_'))):
                acoes_reais.append(a['action'])

        motivo_id = c.get('reason_id') or ''
        if motivo_id and motivo_id not in motivos:
            try:
                # Motivos são em árvore: o filho sozinho pode ser só "Chegou bem"; o pai diz o problema
                m = ml.get(f'/post-purchase/v1/claims/reasons/{motivo_id}')
                texto = m.get('detail') or motivo_id
                if m.get('parent_id'):
                    pai = ml.get(f"/post-purchase/v1/claims/reasons/{m['parent_id']}").get('detail') or ''
                    texto = f'{pai} ({texto.lower()})' if pai else texto
                motivos[motivo_id] = texto
            except Exception:
                motivos[motivo_id] = motivo_id

        devolucao = None
        if c.get('type') == 'returns' or c.get('related_entities'):
            try:
                dv = ml.get(f"/post-purchase/v2/claims/{c['id']}/returns")
                devolucao = DEVOLUCAO.get(dv.get('status') or '', dv.get('status'))
            except Exception:
                pass  # claim sem devolução ainda: 404

        mediacao = c.get('stage') == 'dispute'
        pedido = str(c['resource_id']) if c.get('resource') == 'order' else None
        if pedido and pedido not in pedidos:
            try:
                o = ml.get(f'/orders/{pedido}')
                pedidos[pedido] = {
                    'itens': [f"{it['quantity']}x {(it.get('item') or {}).get('seller_sku') or (it.get('item') or {}).get('title')}"
                              for it in o.get('order_items') or []],
                    'comprador': (o.get('buyer') or {}).get('nickname'), 'total': o.get('total_amount')}
            except Exception:
                pedidos[pedido] = {'itens': [], 'comprador': None, 'total': None}
        tipo = c.get('type') or ''
        lista.append({
            'id': c['id'],
            'tipo': 'Devolução' if tipo == 'returns' else 'Reclamação' if tipo == 'mediations' else tipo[:1].upper() + tipo[1:],
            'mediacao': mediacao, 'motivo': motivos.get(motivo_id, motivo_id), 'pedido': pedido,
            'itens': (pedidos.get(pedido) or {}).get('itens', []), 'comprador': (pedidos.get(pedido) or {}).get('comprador'),
            'total': (pedidos.get(pedido) or {}).get('total'), 'data': c.get('date_created'), 'atualizada': c.get('last_updated'),
            'acoes': acoes, 'prazo': prazo, 'full': bool(c.get('fulfilled')),
            # Mediação em que o vendedor só pode mandar mensagem (ex.: Full, devolução em revisão) fica com o ML:
            # só acompanhar. Precisa de ação quando é obrigatória, tem prazo ou há uma ação de verdade (reembolso etc.)
            'precisa': obrigatoria or prazo is not None or (mediacao and bool(acoes_reais)),
            'devolucao': devolucao,
            'link': (f'https://www.mercadolivre.com.br/vendas/{pedido}/detalhe' if pedido
                     else 'https://www.mercadolivre.com.br/post-purchase/post-sales?main.filter=problems-to-manage'),
        })
    # Quem precisa de ação primeiro (prazo mais curto antes), depois as mais recentes
    lista.sort(key=lambda x: x['data'] or '', reverse=True)
    lista.sort(key=lambda x: x['prazo'] or '9')
    lista.sort(key=lambda x: x['precisa'], reverse=True)
    return {'total': len(lista), 'acao': sum(1 for x in lista if x['precisa']), 'lista': lista}


def etiquetas():
    """Resumo das vendas aguardando NF ou etiqueta (a mesma lista da aba Etiquetas, com cache próprio de 30 s)."""
    from app.etiquetas import processamento, rotas
    vendas, _ = rotas._listar()
    job = processamento.em_andamento()
    em_lote = {v['venda'] for v in job['vendas']} if job else set()
    nf = prontas = sem_fiscal = 0
    lista = []
    for v in vendas:
        if v.get('situacao') == 'a_liberar':  # o ML ainda vai liberar a etiqueta: nada a fazer agora
            continue
        if v.get('sem_dados_fiscais'):
            sem_fiscal += 1
            situacao = 'sem_fiscal'
        elif v.get('situacao') == 'pronta':
            prontas += 1
            situacao = 'pronta'
        else:  # aguardando NF, gerando NF ou aguardando etiqueta: ainda não dá para imprimir
            nf += 1
            situacao = 'nf'
        lista.append({'venda': v['venda'], 'situacao': situacao, 'comprador': v.get('comprador') or '',
                      'total': v.get('total') or 0, 'data': v.get('data'), 'entrega': v.get('entrega'),
                      'itens': [f"{it['qtd']}x {it.get('sku') or it.get('titulo')}" for it in v.get('itens') or []],
                      'em_processamento': v['venda'] in em_lote})
    return {'nf': nf, 'prontas': prontas, 'sem_fiscal': sem_fiscal, 'lista': lista}


def ferias(ml, memoria):
    """Férias ativas da conta padrão e as vendas pagas que ainda esperam o prazo de disponibilidade
    (manufacturing_ending_date no futuro). Sem férias ativas não chama o ML."""
    from app import db, ml as app_ml
    from app.ferias import contas, rodada
    conta = app_ml.token_padrao()
    with db.conectar('ml_vendas') as con:
        f = rodada.atual(con, conta)
    if not f or f['status'] not in ('ativa', 'encerrando'):
        memoria.clear()
        return {'ativa': False}
    dias = int(f['dias'])
    saida = {'ativa': True, 'encerrando': f['status'] == 'encerrando', 'conta': contas.rotulo(conta),
             'inicio': f['inicio'].isoformat(), 'fim': (f['inicio'] + timedelta(days=dias - 1)).isoformat(),
             'volta': (f['inicio'] + timedelta(days=dias)).isoformat(), 'prazo_hoje': rodada.alvo(f, rodada.hoje())}
    if memoria.get('ferias_id') != f['id'] or (memoria.get('quando') or 0) < time.time() - PRAZO_SEGUNDOS:
        memoria.clear()
        memoria.update({'ferias_id': f['id'], 'quando': int(time.time()), **_aguardando(ml, f['inicio'])})
    saida.update({k: memoria[k] for k in ('aguardando', 'proxima', 'ultima')}, contado=memoria['quando'])
    return saida


def _aguardando(ml, inicio):
    """Vendas (pacote conta uma vez) pagas desde a véspera do início com o prazo de disponibilidade ainda correndo."""
    desde = datetime.combine(inicio - timedelta(days=1), datetime.min.time(), FUSO)
    agora = datetime.now(timezone.utc)
    vendas, offset = {}, 0
    while True:
        r = ml.get('/orders/search', {'seller': ml.uid, 'order.status': 'paid', 'sort': 'date_desc', 'limit': 50,
                                      'offset': offset, 'order.date_closed.from': desde.isoformat(timespec='milliseconds')})
        for o in r.get('results') or []:
            fim = o.get('manufacturing_ending_date')
            if fim and datetime.fromisoformat(fim) > agora:
                venda = str(o.get('pack_id') or o['id'])
                vendas[venda] = min(vendas.get(venda, fim), fim)
        offset += 50
        if offset >= min(int((r.get('paging') or {}).get('total') or 0), 10000):
            break
    datas = sorted(vendas.values())
    return {'aguardando': len(vendas), 'proxima': datas[0] if datas else None, 'ultima': datas[-1] if datas else None}


class _Cache:
    """Arquivo do cache com trava: duas abas ao mesmo tempo, a segunda espera e usa o resultado da primeira."""

    def __enter__(self):
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(CACHE, 'a+', encoding='utf-8')
        fcntl.flock(self.f, fcntl.LOCK_EX)
        self.f.seek(0)
        try:
            self.dados = json.loads(self.f.read() or '{}')
        except ValueError:
            self.dados = {}
        return self

    def gravar(self, dados):
        self.f.seek(0)
        self.f.truncate()
        self.f.write(json.dumps(dados, ensure_ascii=False))
        self.f.flush()

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def dados(forcar=False):
    with _Cache() as cache:
        c = cache.dados
        if not forcar and (c.get('quando') or 0) > time.time() - CACHE_SEGUNDOS and 'dados' in c:
            return {**c['dados'], 'cache': True}
        itens, motivos, pedidos = c.get('itens') or {}, c.get('motivos_v2') or {}, c.get('pedidos') or {}
        prazos = c.get('prazos') or {}
        anterior = c.get('dados') or {}
        saida = {'quando': datetime.now(FUSO).isoformat(timespec='seconds')}
        ml = _cliente()
        for bloco, buscar in (('perguntas', lambda: perguntas(ml, itens)),
                              ('reclamacoes', lambda: reclamacoes(ml, motivos, pedidos)),
                              ('etiquetas', etiquetas),
                              ('ferias', lambda: ferias(ml, prazos))):
            try:
                saida[bloco] = buscar()
            except Exception as e:
                log.error('Dash (%s): %s', bloco, e)
                # Mantém o último resultado bom e avisa que está desatualizado
                bom = anterior.get(bloco) if isinstance(anterior.get(bloco), dict) and 'erro' not in anterior[bloco] else {}
                saida[bloco] = {**bom, 'erro': str(e),
                                'desde': (anterior.get(bloco) or {}).get('desde') or anterior.get('quando')}
        # Memórias limitadas: anúncios e pedidos mais recentes bastam
        itens = dict(list(itens.items())[-200:])
        pedidos = dict(list(pedidos.items())[-100:])
        cache.gravar({'quando': int(time.time()), 'dados': saida, 'itens': itens, 'motivos_v2': motivos, 'pedidos': pedidos,
                     'prazos': prazos})
        return saida


def responder(pergunta, texto):
    """Responde a pergunta no ML e zera a validade do cache (a próxima leitura vai ao ML)."""
    texto = (texto or '').strip()
    if not texto or len(texto) > 2000:
        raise ValueError('A resposta precisa ter de 1 a 2000 caracteres.')
    r = _cliente().requisitar('POST', '/answers', corpo={'question_id': pergunta, 'text': texto}, repetir=False)
    if not 200 <= r.status_code < 300:
        try:
            msg = r.json().get('message')
        except ValueError:
            msg = None
        raise RuntimeError(f'ML respondeu {r.status_code}: {msg or r.text[:200]}')
    with _Cache() as cache:
        cache.gravar({**cache.dados, 'quando': 0})
