"""Lote do preço antigo e avisos de estoque da aba Full (tabelas full_lote_antigo e full_avisos).

A foto guarda, por estoque Full (inventory_id), as unidades disponíveis naquela hora: são do preço antigo.
As vendas pelo Full depois da foto abatem o lote (o que entra depois é do preço novo). Quando acaba, o aviso
vai ao Discord com o cargo. Os avisos de entrada e de estoque zerado ficam só na aba.

Roda no fim de cada cópia do estoque Full (app/vendas/full.py).
"""
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from app import config, db, discord

log = logging.getLogger('full')
FUSO = ZoneInfo('America/Sao_Paulo')


def agora():
    return datetime.now(FUSO).replace(tzinfo=None, microsecond=0)


def vendas_desde(con, desde):
    """Itens vendidos pelo Full desde a data (canceladas fora): [(anuncio, variacao, data_venda, qtd)]."""
    if desde is None:
        return []
    return [(v['anuncio'], v['variacao'], v['data_venda'], int(v['qtd'])) for v in db.consultar(con, """
        SELECT i.anuncio, i.variacao, p.data_venda, i.qtd FROM itens i JOIN pedidos p ON p.id = i.pedido_id
        WHERE i.do_full AND NOT p.cancelada AND p.data_venda >= %s""", [desde])]


def vendidas(vendas, anuncios, desde):
    """Unidades vendidas desde a data pelos anúncios do estoque (anúncio sem variação conta todas)."""
    chaves = {(a['id'], a.get('variacao')) for a in anuncios}
    inteiros = {a['id'] for a in anuncios if a.get('variacao') is None}
    return sum(q for anuncio, variacao, dia, q in vendas
               if dia >= desde and (anuncio in inteiros or (anuncio, variacao) in chaves))


def avisos_de_estoque(anteriores, linhas, estoques, vendas, momento):
    """Compara a leitura anterior com a de agora. Entrada = total agora − total antes + vendido no meio
    (o total soma disponível e indisponível, para avaria ou conferência não parecerem entrada).

    anteriores: {inv: {'disponivel', 'indisponivel', 'lido_em'}}; linhas: {inv: linha do full.py};
    estoques: {inv: (disponivel, indisponivel)}. Sem leitura anterior nenhuma (tabela vazia), não avisa nada.
    """
    if not anteriores:
        return []
    avisos = []
    for inv, l in linhas.items():
        disponivel, indisponivel = estoques[inv]
        antes = anteriores.get(inv)
        if antes is None:
            entrada = disponivel + indisponivel
        else:
            vendido = vendidas(vendas, l['anuncios'], antes['lido_em']) if antes['lido_em'] else 0
            entrada = disponivel + indisponivel - antes['disponivel'] - antes['indisponivel'] + vendido
        base = {'inventory_id': inv, 'anuncio': l['anuncio'], 'sku': l['sku'], 'criado_em': momento}
        if entrada > 0:
            avisos.append({**base, 'tipo': 'entrou', 'qtd': entrada})
        if antes is not None and antes['disponivel'] > 0 and disponivel == 0:
            avisos.append({**base, 'tipo': 'zerou', 'qtd': None})
    return avisos


def gravar_avisos(con, avisos):
    with con.cursor() as cur:
        for a in avisos:
            cur.execute('INSERT INTO full_avisos (criado_em, inventory_id, tipo, qtd, anuncio, sku) VALUES (%s, %s, %s, %s, %s, %s)',
                        [a['criado_em'], a['inventory_id'], a['tipo'], a['qtd'], a['anuncio'], a['sku']])


def tirar_foto(con):
    """Nova foto do preço antigo com o estoque disponível de agora (substitui a anterior). Estoque zerado não entra:
    não tem unidade do preço antigo para acabar. con em autocommit."""
    momento = agora()
    con.begin()
    try:
        with con.cursor() as cur:
            cur.execute('DELETE FROM full_lote_antigo')
            for e in db.consultar(con, 'SELECT inventory_id, disponivel, anuncios FROM full_anuncios WHERE disponivel > 0'):
                anuncios = [{'id': a['id'], 'variacao': a.get('variacao'), 'sku': a.get('sku') or '', 'preco': a.get('preco')}
                            for a in json.loads(e['anuncios'] or '[]')]
                cur.execute('INSERT INTO full_lote_antigo (inventory_id, foto_em, qtd, anuncios) VALUES (%s, %s, %s, %s)',
                            [e['inventory_id'], momento, int(e['disponivel']), json.dumps(anuncios, ensure_ascii=False)])
        con.commit()
    except BaseException:
        con.rollback()
        raise
    return conferir(con)


def preco_subiu(foto, atuais):
    """Todos os anúncios da foto que ainda estão no Full têm preço acima do da foto."""
    comparados = [(a.get('preco'), atuais.get(a['id'])) for a in foto if a['id'] in atuais]
    return bool(comparados) and all(antes is not None and agora_ is not None and agora_ > antes for antes, agora_ in comparados)


def conferir(con):
    """Abate as vendas do lote antigo, marca o que acabou, avisa no Discord e vê se o preço já subiu. con em autocommit."""
    lotes = db.consultar(con, 'SELECT * FROM full_lote_antigo')
    if not lotes:
        return {'lotes': 0, 'acabaram': 0}
    momento = agora()
    vendas = vendas_desde(con, min(l['foto_em'] for l in lotes))
    atuais = {}
    for e in db.consultar(con, 'SELECT anuncios FROM full_anuncios'):
        for a in json.loads(e['anuncios'] or '[]'):
            atuais[a['id']] = a.get('preco')
    acabaram = []
    with con.cursor() as cur:
        for l in lotes:
            anuncios = json.loads(l['anuncios'] or '[]')
            vendido = vendidas(vendas, anuncios, l['foto_em'])
            acabou = l['acabou_em'] or (momento if l['qtd'] > 0 and vendido >= l['qtd'] else None)
            mudou = l['preco_mudado_em'] or (momento if acabou and preco_subiu(anuncios, atuais) else None)
            cur.execute('UPDATE full_lote_antigo SET vendidas = %s, conferido_em = %s, acabou_em = %s, preco_mudado_em = %s '
                        'WHERE inventory_id = %s', [vendido, momento, acabou, mudou, l['inventory_id']])
            if acabou and not l['acabou_em']:
                principal = anuncios[0] if anuncios else {'id': '', 'sku': ''}
                cur.execute("INSERT INTO full_avisos (criado_em, inventory_id, tipo, qtd, anuncio, sku) "
                            "VALUES (%s, %s, 'lote_antigo', %s, %s, %s)",
                            [momento, l['inventory_id'], l['qtd'], principal['id'], principal.get('sku') or ''])
            if acabou and not mudou and not l['avisado_em']:
                acabaram.append({**l, 'anuncios': anuncios, 'vendidas': vendido})
    if acabaram and avisar(acabaram):
        marcas = ','.join(['%s'] * len(acabaram))
        with con.cursor() as cur:
            cur.execute(f'UPDATE full_lote_antigo SET avisado_em = %s WHERE inventory_id IN ({marcas})',
                        [momento] + [l['inventory_id'] for l in acabaram])
    return {'lotes': len(lotes), 'acabaram': len(acabaram)}


def avisar(acabaram):
    """Uma mensagem com todos os anúncios cujo lote antigo acabou. Sem webhook, fica para a próxima conferência."""
    webhook, cargo = config.FULL_DISCORD_WEBHOOK, config.FULL_DISCORD_CARGO
    if not webhook:
        return False
    linhas = []
    for l in sorted(acabaram, key=lambda x: (x['anuncios'][0].get('sku') or '') if x['anuncios'] else ''):
        anuncios = ', '.join(a['id'] for a in l['anuncios']) or l['inventory_id']
        sku = next((a.get('sku') for a in l['anuncios'] if a.get('sku')), '') or '(sem SKU)'
        linhas.append(f"• **{sku}** · {anuncios} · vendeu as {l['qtd']} do preço antigo")
    titulo = (f'🚚 Full: {len(acabaram)} anúncios precisam de preço novo' if len(acabaram) > 1
              else '🚚 Full: 1 anúncio precisa de preço novo')
    texto = '\n'.join(linhas)
    if len(texto) > 3900:
        texto = texto[:3900].rsplit('\n', 1)[0] + '\n…'
    embed = {'title': titulo, 'color': 0xEF4444,
             'description': texto + '\n\nO estoque do preço antigo acabou: o que está no Full agora é do lote novo.'}
    if config.PAINEL_URL:
        embed['url'] = config.PAINEL_URL + '/full/'
    return discord.enviar(webhook, {'content': f'<@&{cargo}>' if cargo else '',
                                    'allowed_mentions': {'roles': [cargo] if cargo else []}, 'embeds': [embed]})
