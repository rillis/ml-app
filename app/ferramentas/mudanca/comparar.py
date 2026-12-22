"""Compara a planilha editada com o que foi baixado e monta o plano de mudanças (não chama o ML).

Uso:  python -m app.ferramentas.mudanca.comparar caminho/da/planilha.xlsx

O plano leva a conta do download (a gravação vai sempre para ela). Só entra no plano o que é diferente do retrato
do download, nas colunas editáveis. O resto é ignorado: colunas não editáveis, colunas criadas por você, linhas
sem ID e o que não vale para aquela linha (vira aviso). Valor inválido numa coluna editável vira erro da linha
(não entra). O plano fica em data/mudanca/plano-<id>.json e também volta para o site.
"""
import argparse
import json
import re
from pathlib import Path

from openpyxl import load_workbook

from app.ferramentas.mudanca import (COLS_ANUNCIOS, COLS_PRODUTOS, DADOS, EDITAVEL_STATUS, FIXAS, PRAZO_MAX, STATUS, agora, conta_de,
                     gravar_json, retrato)

DE_STATUS = {v.lower(): k for k, v in STATUS.items()}


class Falha(Exception):
    pass


def numero(v):
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    t = re.sub(r'R\$|\s', '', str(v))
    if ',' in t:
        t = t.replace('.', '').replace(',', '.')
    return float(t)  # ValueError: a linha vira erro


def ler_aba(wb, nome, cols):
    if nome not in wb.sheetnames:
        raise Falha(f'A planilha não tem a aba "{nome}"')
    linhas = list(wb[nome].iter_rows(values_only=True))
    cab = [str(c or '').strip() for c in (linhas[0] if linhas else [])]
    # só a coluna que liga a linha ao anúncio/produto é obrigatória; o que não veio não é comparado
    pos = {chave: cab.index(titulo) for titulo, chave, _, _ in cols if titulo in cab}
    if FIXAS[nome] not in pos:
        titulo = next(c[0] for c in cols if c[1] == FIXAS[nome])
        raise Falha(f'Aba "{nome}" sem a coluna "{titulo}": não mude os cabeçalhos')
    vistas, lidas = {}, []
    for n, row in enumerate(linhas[1:], start=2):
        l = {k: (row[i] if i < len(row) else None) for k, i in pos.items()}
        ident = str(l[FIXAS[nome]] or '').strip().upper()
        if not ident:  # linha sem ID: de cálculo ou apagada, não é comparada
            continue
        vistas.setdefault(ident, []).append(n)
        lidas.append((n, ident, l))
    for n, ident, l in lidas:
        yield n, ident, l, vistas[ident]


def comparar(arq):
    wb = load_workbook(arq, data_only=True)
    if 'Leia-me' not in wb.sheetnames or not wb['Leia-me']['B1'].value:
        raise Falha('Esta planilha não veio da aba Mudança (falta o código na aba Leia-me)')
    id_ = str(wb['Leia-me']['B1'].value).strip()
    r = retrato(id_)
    if not r:
        raise Falha(f'Não achei o download {id_}: baixe a planilha de novo')
    mudancas, erros, avisos = [], [], []

    def erro(aba, n, ident, texto):
        erros.append({'aba': aba, 'linha': n, 'id': ident, 'erro': texto})

    def repetida(aba, n, ident, linhas):
        if len(linhas) < 2:
            return False
        if n == linhas[0]:  # um erro só por ID repetido
            erro(aba, n, ident, f'Aparece nas linhas {", ".join(map(str, linhas))}: nenhuma delas entra')
        return True

    for n, cod, l, linhas in ler_aba(wb, 'Anúncios', COLS_ANUNCIOS):
        a = r['anuncios'].get(cod)
        if not a:
            avisos.append(f'Anúncios, linha {n}: {cod} não estava no download; ignorei')
            continue
        if repetida('Anúncios', n, cod, linhas):
            continue
        st = DE_STATUS.get(str(l['status'] or '').strip().lower()) if 'status' in l else a['status']
        if a['status'] not in EDITAVEL_STATUS:  # em revisão, inativo...: só avisa se tentaram mudar
            if st != a['status']:
                avisos.append(f'{cod}: status {STATUS[a["status"]]} não muda por aqui; ignorei')
        elif st is None or st not in EDITAVEL_STATUS:
            erro('Anúncios', n, cod, f'Status "{l["status"]}" inválido: use Ativo ou Pausado')
        elif st != a['status']:
            mudancas.append({'nivel': 'anuncio', 'id': cod, 'up': a['up'], 'sku': a['sku'], 'campo': 'status',
                             'antes': a['status'], 'depois': st})
        try:
            preco = numero(l['preco']) if 'preco' in l else a['preco']
        except ValueError:
            erro('Anúncios', n, cod, f'Preço "{l["preco"]}" não é número')
            preco = a['preco']
        if preco is None or preco <= 0:
            erro('Anúncios', n, cod, 'Preço vazio ou zero')
        elif round(preco, 2) != round(a['preco'], 2):
            if preco != round(preco, 2):
                avisos.append(f'{cod}: preço {preco} arredondado para {round(preco, 2)}')
            mudancas.append({'nivel': 'anuncio', 'id': cod, 'up': a['up'], 'sku': a['sku'], 'campo': 'preco',
                             'antes': a['preco'], 'depois': round(preco, 2)})

    for n, up, l, linhas in ler_aba(wb, 'Produtos', COLS_PRODUTOS):
        p = r['produtos'].get(up)
        if not p:
            avisos.append(f'Produtos, linha {n}: {up} não estava no download; ignorei')
            continue
        if repetida('Produtos', n, up, linhas):
            continue
        sku = str(l['sku'] if l['sku'] is not None else '').strip() if 'sku' in l else (p['sku'] or '')
        if sku != (p['sku'] or ''):
            if not sku:
                erro('Produtos', n, up, 'SKU vazio')
            elif len(sku) > 60:
                erro('Produtos', n, up, 'SKU com mais de 60 caracteres')
            else:
                mudancas.append({'nivel': 'produto', 'id': up, 'up': up, 'sku': p['sku'], 'campo': 'sku',
                                 'antes': p['sku'], 'depois': sku, 'anuncios': p['anuncios']})
        try:
            est = numero(l['estoque_local']) if 'estoque_local' in l else p['estoque_local']
            if est is None or est < 0 or est != int(est):
                raise ValueError
            est = int(est)
        except ValueError:
            erro('Produtos', n, up, f'Estoque local "{l["estoque_local"]}" inválido: número inteiro, 0 ou mais')
            est = p['estoque_local']
        if est != p['estoque_local']:
            if not p['tem_up']:
                avisos.append(f'{up}: anúncio do modelo antigo, o estoque não muda por aqui; ignorei')
            else:
                mudancas.append({'nivel': 'produto', 'id': up, 'up': up, 'sku': p['sku'], 'campo': 'estoque_local',
                                 'antes': p['estoque_local'], 'depois': est, 'anuncios': p['anuncios']})
        try:
            pz = numero(l['prazo']) if 'prazo' in l else p['prazo']
            if pz is not None and (pz < 0 or pz != int(pz) or pz > PRAZO_MAX):
                raise ValueError
            pz = int(pz) if pz else None  # vazio ou 0 = sem prazo
        except ValueError:
            erro('Produtos', n, up, f'Prazo "{l["prazo"]}" inválido: de 0 a {PRAZO_MAX} dias')
            pz = p['prazo']
        if pz != p['prazo']:
            if p['full']:
                avisos.append(f'{up}: produto no Full não aceita prazo de disponibilidade; ignorei')
            else:
                mudancas.append({'nivel': 'produto', 'id': up, 'up': up, 'sku': p['sku'], 'campo': 'prazo',
                                 'antes': p['prazo'], 'depois': pz, 'anuncios': p['anuncios']})

    plano = {'id': id_, 'criado': agora(), 'download': r['gerado'], 'filtros': r['filtros'], 'planilha': r['planilha'],
             'recebida': Path(arq).name,
             'conta': conta_de(r), 'conta_rotulo': r.get('conta_rotulo') or conta_de(r), 'user_id': r.get('user_id'),
             'mudancas': mudancas, 'erros': erros, 'avisos': avisos,
             'contagem': {c: sum(m['campo'] == c for m in mudancas) for c in ('preco', 'status', 'sku', 'estoque_local', 'prazo')}}
    gravar_json(DADOS / f'plano-{id_}.json', plano)
    gravar_json(DADOS / 'ultimo-plano.json', plano)
    return plano


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('planilha')
    p = comparar(ap.parse_args().planilha)
    print(json.dumps({k: p[k] for k in ('contagem', 'erros', 'avisos')}, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
