"""Grava no ML o plano da mudança em massa (data/mudanca/plano-<id>.json).

Uso:  python -m app.ferramentas.mudanca.aplicar --plano <id>

Para cada mudança:
  1. relê o anúncio (ou o estoque do produto) e confere que o valor ainda é o do download; se mudou por fora,
     pula e avisa (não sobrescreve o que foi mudado no painel depois do download);
  2. grava: preço e status por anúncio; SKU e prazo uma vez por produto (o ML replica nos outros anúncios do
     produto); estoque local no depósito do produto (com a versão do estoque);
  3. relê no fim e confere o que ficou gravado.
Grava sempre na conta do download (o token guardado no plano), conferindo antes que o token ainda é do mesmo vendedor.
O resultado de cada mudança fica em data/mudanca/resultado-<id>.json.
"""
import argparse
import logging
import sys

from tqdm import tqdm

from app.ferramentas.comum import ml
from app.ferramentas.comum.ml import sku_de
from app.ferramentas.mudanca import DADOS, agora, conferir_conta, conta_de, gravar_json, ler_itens, ler_json, prazo_de
from app.ferramentas.mudanca.historico import guardar_anterior

CAMPOS = 'id,status,price,attributes,sale_terms,user_product_id,catalog_listing,available_quantity'
log = logging.getLogger('mudanca')


def carregar_plano(id_):
    plano = ler_json(DADOS / f'plano-{id_}.json')
    if not plano:
        raise SystemExit(f'Plano {id_} não encontrado: envie a planilha de novo')
    return plano


def aplicar(c, id_):
    plano = carregar_plano(id_)
    muds = plano['mudancas']
    if not muds:
        raise SystemExit('O plano não tem mudanças')
    guardar_anterior(id_)
    for m in muds:
        m.update(resultado='pendente', motivo='')

    def salvar():
        cont = {r: sum(m['resultado'] == r for m in muds) for r in ('ok', 'pulado', 'erro', 'conferir', 'enviado', 'pendente')}
        res = {'id': id_, 'aplicado': agora(), 'conta': conta_de(plano), 'conta_rotulo': plano.get('conta_rotulo'),
               'planilha': plano.get('planilha'), 'recebida': plano.get('recebida'), 'contagem': cont, 'mudancas': muds, 'requisicoes': c.contagem['requisicoes']}
        gravar_json(DADOS / f'resultado-{id_}.json', res)
        gravar_json(DADOS / 'ultimo-resultado.json', res)
        return cont

    def pular(m, motivo, resultado='pulado'):
        m.update(resultado=resultado, motivo=motivo)
        log.warning(f'{m["sku"] or m["id"]} {m["campo"]}: {motivo}')

    # 1. estado de agora (um anúncio de cada produto basta para SKU e prazo)
    por_anuncio = [m for m in muds if m['nivel'] == 'anuncio']
    por_produto = [m for m in muds if m['nivel'] == 'produto' and m['campo'] in ('sku', 'prazo')]
    estoques = [m for m in muds if m['campo'] == 'estoque_local']
    ids = list(dict.fromkeys([m['id'] for m in por_anuncio] + [m['anuncios'][0] for m in por_produto]))
    log.info(f'{len(muds)} mudanças: lendo o estado atual de {len(ids)} anúncios e {len(estoques)} estoques...')
    agora_ = {b['id']: b for b in ler_itens(c, ids, CAMPOS)}

    # 2. monta um PUT por anúncio (preço + SKU + prazo juntos) e o status à parte
    corpos, status = {}, {}
    for m in por_anuncio:
        b = agora_.get(m['id'])
        if not b:
            pular(m, 'anúncio não encontrado no ML')
            continue
        atual = b.get('price') if m['campo'] == 'preco' else b.get('status')
        if (round(atual, 2) if m['campo'] == 'preco' else atual) != m['antes']:
            pular(m, f'mudou no ML depois do download (agora {atual})')
            continue
        if m['campo'] == 'status':
            status[m['id']] = m
            continue
        corpos.setdefault(m['id'], {'corpo': {}, 'muds': []})
        corpos[m['id']]['corpo']['price'] = m['depois']
        corpos[m['id']]['muds'].append(m)
    for m in por_produto:
        alvo = next((a for a in m['anuncios'] if a in corpos), m['anuncios'][0])  # junta com um PUT de preço
        b = agora_.get(m['anuncios'][0])
        if not b:
            pular(m, 'anúncio do produto não encontrado no ML')
            continue
        atual = sku_de(b) if m['campo'] == 'sku' else prazo_de(b)
        if atual != m['antes']:
            pular(m, f'mudou no ML depois do download (agora {atual})')
            continue
        d = corpos.setdefault(alvo, {'corpo': {}, 'muds': []})
        if m['campo'] == 'sku':
            d['corpo'].setdefault('attributes', []).append({'id': 'SELLER_SKU', 'value_name': m['depois']})
        else:
            d['corpo'].setdefault('sale_terms', []).append(
                {'id': 'MANUFACTURING_TIME', 'value_name': f'{m["depois"]} dias'} if m['depois']
                else {'id': 'MANUFACTURING_TIME', 'value_id': None, 'value_name': None})
        d['muds'].append(m)

    try:
        return gravar(c, corpos, status, estoques, muds, pular, salvar)
    except (KeyboardInterrupt, ml.MLError):
        salvar()  # o que já foi enviado fica registrado
        raise


def gravar(c, corpos, status, estoques, muds, pular, salvar):
    total = len(corpos) + len(status) + len(estoques)
    pb = tqdm(total=total, desc='Gravando', unit='item', dynamic_ncols=True,
              bar_format='{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}]')
    for item, d in corpos.items():
        try:
            c.put(f'/items/{item}', d['corpo'])
            for m in d['muds']:
                m['resultado'] = 'enviado'
        except ml.MLError as e:
            for m in d['muds']:
                pular(m, f'o ML recusou: {e}', 'erro')
        pb.update(1)
    for item, m in status.items():
        try:
            c.put(f'/items/{item}', {'status': m['depois']})
            m['resultado'] = 'enviado'
        except ml.MLError as e:
            pular(m, f'o ML recusou: {e}', 'erro')
        pb.update(1)

    # 3. estoque local: no depósito do produto, com a versão atual do estoque
    for m in estoques:
        try:
            js, headers = c.get_com_headers(f'/user-products/{m["up"]}/stock')
            versao = next((v for k, v in headers.items() if k.lower() == 'x-version'), None)
            dep = [l for l in js.get('locations') or [] if l.get('type') == 'seller_warehouse']
            atual = sum(l.get('quantity') or 0 for l in dep)
            if atual != m['antes']:
                pular(m, f'mudou no ML depois do download (agora {atual}; pode ter tido venda)')
            elif len(dep) != 1:
                pular(m, f'o produto tem {len(dep)} depósitos: mude no painel')
            else:
                loja = {'store_id': dep[0]['store_id'], 'network_node_id': dep[0]['network_node_id']}
                c.put(f'/user-products/{m["up"]}/stock/type/seller_warehouse',
                      {'locations': [{**loja, 'quantity': m['depois']}]}, headers={'x-version': str(versao)})
                m['resultado'] = 'enviado'
        except ml.MLError as e:
            pular(m, f'o ML recusou: {e}', 'erro')
        pb.update(1)
    pb.close()

    # 4. confere o que ficou gravado
    enviados = [m for m in muds if m['resultado'] == 'enviado']
    if enviados:
        log.info(f'Conferindo {len(enviados)} mudanças...')
        ids = list(dict.fromkeys(m['id'] if m['nivel'] == 'anuncio' else m['anuncios'][0]
                                 for m in enviados if m['campo'] != 'estoque_local'))
        depois = {b['id']: b for b in ler_itens(c, ids, CAMPOS)}
        for m in enviados:
            if m['campo'] == 'estoque_local':
                js = c.get(f'/user-products/{m["up"]}/stock')
                valor = sum(l.get('quantity') or 0 for l in js.get('locations') or [] if l.get('type') == 'seller_warehouse')
            else:
                b = depois.get(m['id'] if m['nivel'] == 'anuncio' else m['anuncios'][0]) or {}
                valor = {'preco': b.get('price'), 'status': b.get('status'), 'sku': sku_de(b),
                         'prazo': prazo_de(b)}[m['campo']]
            if valor == m['depois'] or (m['campo'] == 'preco' and valor is not None and round(valor, 2) == m['depois']):
                m['resultado'] = 'ok'
            else:
                pular(m, f'o ML aceitou, mas ficou {valor}: confira no painel', 'conferir')

    cont = salvar()
    log.info(f'Pronto: {cont["ok"]} gravadas, {cont["pulado"]} puladas, {cont["erro"]} com erro, '
             f'{cont["conferir"]} para conferir · requisições: {c.contagem["requisicoes"]}')
    return cont


def main():
    logging.basicConfig(format='%(message)s', level=logging.INFO)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--plano', required=True)
    args = ap.parse_args()
    trava = ml.travar_busca()  # noqa: F841
    id_ = args.plano.strip()
    plano = carregar_plano(id_)
    conta = conta_de(plano)
    log.info(f'Conta {plano.get("conta_rotulo") or conta} (token {conta})')
    try:
        conferir_conta(conta, plano.get('user_id'))
        aplicar(ml.MLClient(token=conta), id_)
    except KeyboardInterrupt:
        log.warning('Parado no meio: confira o resultado; o que foi enviado já está no ML.')
        sys.exit(130)
    except ml.MLError as e:
        log.error(f'Erro no ML: {e}')
        sys.exit(1)


if __name__ == '__main__':
    main()
