"""Baixa os anúncios do ML numa planilha para editar (mudança em massa).

Uso:  python -m app.ferramentas.mudanca.baixar [--conta <token>] [--status active,paused] [--tipo gold_special,gold_pro] [--envio full,normal]
      python -m app.ferramentas.mudanca.baixar --ids MLB1,MLB2       (teste com alguns anúncios)

Só lê o ML. Requisições: páginas da lista (100 por página, por status) + 1 a cada 20 anúncios + 1 por produto
com Full (para separar o estoque do Full do estoque local). Gera mudanca/saidas/mudanca-AAAA-MM-DD_HHMM.xlsx e
guarda em data/mudanca/retrato-<id>.json o que foi baixado (com a conta), para comparar e gravar na mesma conta
quando a planilha voltar. --conta é o nome do token no ml-tokens (vazio = o padrão do ml-app).
"""
import argparse
import logging
import sys
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from tqdm import tqdm

from app.ferramentas.comum import ml
from app.ferias import contas
from app.ferramentas.comum.ml import excluido, sku_de, titulo_de
from app.ferramentas.mudanca import (COLS_ANUNCIOS, COLS_PRODUTOS, DADOS, EDITAVEL_STATUS, OPCIONAIS, PRAZO_MAX, SAIDAS, STATUS, TIPOS,
                     agora, atributo, colunas,
                     gravar_json, ler_itens, prazo_de)

CAMPOS = ('id,title,family_name,status,listing_type_id,user_product_id,price,available_quantity,shipping,attributes,'
          'seller_custom_field,sale_terms,catalog_listing,sub_status')
log = logging.getLogger('mudanca')


# na busca o anúncio em revisão tem outro nome de status (o anúncio em si continua under_review)
STATUS_BUSCA = {'under_review': 'pending'}


def listar(c, seller, status, **filtros):
    """IDs dos anúncios do status; a busca do ML já filtra tipo (listing_type_id) e Full (logistic_type)."""
    base = {'search_type': 'scan', 'limit': 100, 'status': STATUS_BUSCA.get(status, status), **filtros}
    ids, params = [], dict(base)
    while True:
        r = c.get(f'/users/{seller}/items/search', params)
        if not r.get('results'):
            return ids
        ids += r['results']
        params = {**base, 'scroll_id': r['scroll_id']}


def barra(total, desc):
    return tqdm(total=total, desc=desc, unit='item', dynamic_ncols=True,
                bar_format='{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}]')


def coletar(c, seller, status, tipos, envios, ids_teste):
    if ids_teste:
        ids = ids_teste
    else:
        # os filtros vão na busca, para não ler os dados de anúncio que vai ficar de fora
        ids = []
        tipo = {'listing_type_id': tipos[0]} if len(tipos) == 1 else {}
        for st in status:
            log.info(f'Listando anúncios {STATUS.get(st, st).lower()}...')
            if envios == ['full']:
                ids += listar(c, seller, st, logistic_type='fulfillment', **tipo)
            elif envios == ['normal']:  # não há filtro "não Full": todos menos os do Full
                full_ = set(listar(c, seller, st, logistic_type='fulfillment', **tipo))
                ids += [i for i in listar(c, seller, st, **tipo) if i not in full_]
            else:
                ids += listar(c, seller, st, **tipo)
        ids = list(dict.fromkeys(ids))
    log.info(f'{len(ids)} anúncios: buscando os dados...')
    pb = barra(len(ids), 'Anúncios')
    itens = ler_itens(c, ids, CAMPOS, pb.update)
    pb.close()

    def full(b):
        return (b.get('shipping') or {}).get('logistic_type') == 'fulfillment'
    itens = [b for b in itens if not excluido(b)  # excluído: o ML ainda lista como inativo
             and (not tipos or b.get('listing_type_id') in tipos)
             and (not envios or ('full' if full(b) else 'normal') in envios)]

    anuncios, produtos = {}, {}
    for b in itens:
        up = b.get('user_product_id') or b['id']  # anúncio do modelo antigo vira o próprio "produto"
        marca, modelo = atributo(b, 'BRAND'), atributo(b, 'MODEL')  # já vêm nos atributos: sem requisição a mais
        anuncios[b['id']] = {'codigo': b['id'], 'up': up, 'sku': sku_de(b), 'titulo': titulo_de(b), 'marca': marca, 'modelo': modelo,
                             'tipo': TIPOS.get(b.get('listing_type_id'), b.get('listing_type_id') or ''),
                             'full': full(b), 'status': b.get('status'), 'preco': b.get('price'),
                             'catalogo': bool(b.get('catalog_listing')), 'tem_up': bool(b.get('user_product_id'))}
        p = produtos.setdefault(up, {'up': up, 'anuncios': [], 'titulo': titulo_de(b), 'marca': marca, 'modelo': modelo, 'full': False,
                                     'estoque_full': 0, 'sku': sku_de(b), 'estoque_local': b.get('available_quantity'),
                                     'prazo': prazo_de(b), 'tem_up': bool(b.get('user_product_id'))})
        p['anuncios'].append(b['id'])
        p['full'] = p['full'] or full(b)
        if p['prazo'] is None:
            p['prazo'] = prazo_de(b)
        p['marca'], p['modelo'] = p['marca'] or marca, p['modelo'] or modelo

    # produto com Full: o estoque do anúncio soma Full e local; o do produto separa os dois
    com_full = [p for p in produtos.values() if p['full'] and p['tem_up']]
    if com_full:
        log.info(f'Lendo o estoque de {len(com_full)} produtos com Full...')
        pb = barra(len(com_full), 'Estoque Full')
        for p in com_full:
            js = c.get(f'/user-products/{p["up"]}/stock')
            locs = js.get('locations') or []
            p['estoque_full'] = sum(l.get('quantity') or 0 for l in locs if l.get('type') == 'meli_facility')
            p['estoque_local'] = sum(l.get('quantity') or 0 for l in locs if l.get('type') in ('seller_warehouse', 'selling_address'))
            pb.update(1)
        pb.close()
    return anuncios, produtos


def editavel_produto(l, k):
    """Prazo não vale no Full; estoque local só em produto do modelo novo (user product)."""
    if k == 'prazo':
        return l['full'] != 'Sim'
    if k == 'estoque_local':
        return l['tem_up']
    return True


def planilha(id_, anuncios, produtos, filtros, arq, escolhidas, conta, rotulo):
    wb = Workbook()
    cinza = PatternFill('solid', start_color='D9D9D9')
    verde = PatternFill('solid', start_color='C6EFCE')
    fora = PatternFill('solid', start_color='EDEDED')  # célula de coluna editável que não vale nesta linha

    def aba(ws, cols, linhas, editavel_linha):
        ws.append([c[0] for c in cols])
        for i, (_, _, ed, _) in enumerate(cols, 1):
            cel = ws.cell(row=1, column=i)
            cel.font = Font(bold=True)
            cel.fill = verde if ed else cinza
        for n, l in enumerate(linhas, start=2):
            ws.append([l.get(k) for _, k, _, _ in cols])
            for i, (_, k, ed, _) in enumerate(cols, 1):
                if ed and not editavel_linha(l, k):
                    ws.cell(row=n, column=i).fill = fora
        for i, c in enumerate(cols, 1):
            ws.column_dimensions[get_column_letter(i)].width = c[3]
        ws.freeze_panes = 'B2'
        ws.auto_filter.ref = ws.dimensions
        # sem proteção: dá para criar colunas e linhas de cálculo; a comparação lê só as colunas pelo cabeçalho

    # Anúncios
    wa = wb.active
    wa.title = 'Anúncios'
    ca = colunas(COLS_ANUNCIOS, escolhidas, 'Anúncios')
    letra = lambda cols, k: next((get_column_letter(i) for i, c in enumerate(cols, 1) if c[1] == k), None)  # noqa: E731
    linhas_a = [{**a, 'sku_ref': a['sku'], 'full': 'Sim' if a['full'] else 'Não', 'status': STATUS.get(a['status'], a['status'])}
                for a in sorted(anuncios.values(), key=lambda a: (a['sku'], a['codigo']))]
    aba(wa, ca, linhas_a, lambda l, k: k != 'status' or l['status'] in ('Ativo', 'Pausado'))
    if letra(ca, 'status'):
        dv = DataValidation(type='list', formula1='"Ativo,Pausado"', allow_blank=False,
                            error='Use Ativo ou Pausado', errorTitle='Status')
        wa.add_data_validation(dv)
        for n, l in enumerate(linhas_a, start=2):
            if l['status'] in ('Ativo', 'Pausado'):
                dv.add(f'{letra(ca, "status")}{n}')
    if letra(ca, 'preco'):
        for n in range(2, len(linhas_a) + 2):
            wa[f'{letra(ca, "preco")}{n}'].number_format = '#,##0.00'

    # Produtos
    wp = wb.create_sheet('Produtos')
    linhas_p = [{**p, 'anuncios': ', '.join(p['anuncios']), 'full': 'Sim' if p['full'] else 'Não'}
                for p in sorted(produtos.values(), key=lambda p: (p['sku'], p['up']))]
    cp = colunas(COLS_PRODUTOS, escolhidas, 'Produtos')
    aba(wp, cp, linhas_p, editavel_produto)
    if letra(cp, 'estoque_local'):
        dvq = DataValidation(type='whole', operator='between', formula1='0', formula2='100000', allow_blank=False,
                             error='Número inteiro, 0 ou mais', errorTitle='Estoque local')
        wp.add_data_validation(dvq)
        dvq.add(f'{letra(cp, "estoque_local")}2:{letra(cp, "estoque_local")}{len(linhas_p) + 1}')
    if letra(cp, 'prazo'):
        dvp = DataValidation(type='whole', operator='between', formula1='0', formula2=str(PRAZO_MAX), allow_blank=True,
                             error=f'De 0 a {PRAZO_MAX} dias (vazio ou 0 tira o prazo)', errorTitle='Prazo')
        wp.add_data_validation(dvp)
        dvp.add(f'{letra(cp, "prazo")}2:{letra(cp, "prazo")}{len(linhas_p) + 1}')

    # Leia-me
    wl = wb.create_sheet('Leia-me')
    texto = [
        ('Mudança em massa', True),
        (f'Conta: {rotulo}', True),
        (f'Baixada em {datetime.now():%d/%m/%Y %H:%M}: {len(anuncios)} anúncios, {len(produtos)} produtos. '
         f'Filtros: {filtros}', False),
        ('', False),
        ('Só as colunas de cabeçalho verde são gravadas no ML. O resto (colunas cinza, células cinza-claro e '
         'colunas ou linhas que você criar para cálculos) é ignorado na volta.', False),
        ('Aba Anúncios: Status (Ativo ou Pausado) e Preço valem só para aquele anúncio.', False),
        ('Aba Produtos: SKU, Estoque local e Prazo valem para todos os anúncios do produto (Clássico e Premium).', False),
        ('Prazo: dias de disponibilidade (máximo 60); deixe vazio ou 0 para tirar. Não vale para produto no Full.', False),
        ('Estoque local: o do seu depósito; o Full só muda enviando produto ao ML.', False),
        ('Não mude o ID (MLB), o Produto nem o nome dos cabeçalhos. Linhas apagadas ou sem ID são ignoradas.', False),
        ('Depois de editar, envie esta planilha na aba Mudança: ela mostra as diferenças antes de gravar.', False),
        (f'As mudanças desta planilha vão sempre para a conta {rotulo}, a do download.', False),
        ('', False),
        (f'Código desta planilha (não mude): {id_}', False),
    ]
    for t, negrito in texto:
        wl.append([t])
        wl.cell(row=wl.max_row, column=1).font = Font(bold=negrito, size=13 if negrito else 11)
    wl.column_dimensions['A'].width = 110
    for row in wl.iter_rows():
        row[0].alignment = Alignment(wrap_text=True)
    wl['B1'] = id_  # o código também numa célula fixa, para a comparação achar
    wl['B2'] = conta  # o token da conta (a comparação usa a do retrato; este é só para consulta)
    wl.column_dimensions['B'].hidden = True
    wb.save(arq)


def main():
    logging.basicConfig(format='%(message)s', level=logging.INFO)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--conta', default='', help='nome do token no ml-tokens (vazio = o padrão do ml-app)')
    ap.add_argument('--status', default='active,paused,under_review,inactive')
    ap.add_argument('--tipo', default='', help='gold_special,gold_pro (vazio = os dois)')
    ap.add_argument('--envio', default='', help='full,normal (vazio = os dois)')
    ap.add_argument('--ids', help='teste com alguns anúncios')
    ap.add_argument('--colunas', default=','.join(OPCIONAIS),
                    help='colunas da planilha, além de ID (MLB) e Produto: ' + ','.join(OPCIONAIS))
    args = ap.parse_args()
    status = [s for s in args.status.split(',') if s in STATUS]
    tipos = [t for t in args.tipo.split(',') if t in TIPOS]
    envios = [e for e in args.envio.split(',') if e in ('full', 'normal')]
    ids = list(dict.fromkeys(('MLB' + i.strip().upper().removeprefix('MLB')) for i in (args.ids or '').split(',') if i.strip()))
    if not status and not ids:
        raise SystemExit('Escolha ao menos um status')
    trava = ml.travar_busca()  # noqa: F841
    conta = args.conta.strip() or ml.token_padrao()
    c = ml.MLClient(token=conta)
    rotulo = contas.rotulo(conta)  # apelido da conta no ML (o mesmo do Férias)
    log.info(f'Conta {rotulo} (token {conta})')
    try:
        seller = ml.read_tokens(conta).get('user_id') or c.get('/users/me')['id']
        anuncios, produtos = coletar(c, seller, status, tipos, envios, ids)
    except KeyboardInterrupt:
        log.warning('Parado: nada foi gravado.')
        sys.exit(130)
    except ml.MLError as e:
        log.error(f'Erro no ML: {e}')
        sys.exit(1)
    if not anuncios:
        raise SystemExit('Nenhum anúncio com esses filtros')
    id_ = datetime.now().strftime('%Y%m%d%H%M%S')
    filtros = ('teste: ' + ','.join(ids)) if ids else ' · '.join(filter(None, [
        'status ' + '/'.join(STATUS[s].lower() for s in status),
        ('tipo ' + '/'.join(TIPOS[t] for t in tipos)) if tipos else '',
        ('envio ' + '/'.join(envios)) if envios else '']))
    SAIDAS.mkdir(parents=True, exist_ok=True)
    arq = SAIDAS / f'mudanca-{datetime.now():%Y-%m-%d_%H%M}.xlsx'
    escolhidas = [k for k in args.colunas.split(',') if k in OPCIONAIS]
    planilha(id_, anuncios, produtos, filtros, arq, escolhidas, conta, rotulo)
    da_conta = {'conta': conta, 'conta_rotulo': rotulo, 'user_id': seller}
    gravar_json(DADOS / f'retrato-{id_}.json', {'id': id_, 'gerado': agora(), 'filtros': filtros, 'planilha': arq.name, **da_conta,
                                                'colunas': escolhidas,
                                                'anuncios': anuncios, 'produtos': produtos})
    gravar_json(DADOS / 'ultimo-download.json', {'id': id_, 'gerado': agora(), 'filtros': filtros, 'planilha': arq.name, **da_conta,
                                                 'anuncios': len(anuncios), 'produtos': len(produtos),
                                                 'editaveis_status': sum(a['status'] in EDITAVEL_STATUS for a in anuncios.values())})
    log.info(f'Planilha: {arq.name} ({len(anuncios)} anúncios, {len(produtos)} produtos) · requisições: {c.contagem["requisicoes"]}')


if __name__ == '__main__':
    main()
