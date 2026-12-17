"""Cruza a última coleta (margem/saidas/margem-*.xlsx) com a tabela de preços e calcula custo e margem.

Uso (no servidor):  python -m app.ferramentas.margem.custo [--coleta margem/saidas/margem-....xlsx]

Gera margem/saidas/custo-AAAA-MM-DD_HHMM.xlsx com custo, custo com desconto, lucro, margem, imposto,
lucro líquido e preco_sugerido.

preco_sugerido é o menor preço que dá a margem alvo com a tarifa e o custo de envio da faixa desse preço:
o ML muda o frete nos degraus de DEGRAUS e a tarifa também pode mudar (ex.: menor a partir de R$ 150).
Quando a conta cai perto de um degrau ou em outra faixa, pergunta ao ML a tarifa e o envio da outra faixa
(guardados no banco da busca, então o próximo cálculo da mesma busca não pergunta de novo).
Ao lado sai custo_simples-AAAA-MM-DD_HHMM.xlsx, do jeito antigo: o sugerido com a taxa, adc e frete
do preço atual, sem perguntar nada ao ML.
A margem alvo é a soma de MARGEM_LUCRO + MARGEM_GORDURA + MARGEM_IMPOSTO do .env (padrão 9,5% + 0,5% + 8%).
A margem é antes do imposto e é comparada com essa soma; o imposto (preço × MARGEM_IMPOSTO) e o lucro
líquido (lucro − imposto) aparecem em colunas à parte.
Menos o custo, são fórmulas: mudou o custo na planilha, o resto acompanha.
Ao lado da planilha fica um .json com os mesmos valores já calculados, que o site mostra.
Com uma coleta de teste (teste-*.xlsx), a saída é custo-teste-*.xlsx.

O SKU do anúncio vira custo pelas regras de comum/tabela.py (apelidos, pontuação, barra, "3x").
Se alguma peça não tiver preço, o anúncio fica sem custo e o resumo na tela diz qual faltou.
A coluna diferenca é preco_sugerido - preco (positivo: precisa subir o preço);
diferenca_pct é |diferenca| / preco (sempre positivo).
As colunas tipo (Clássico/Premium) e envio (Full/Normal) vêm da coleta; numa coleta de antes delas,
o tipo vem do margem.db e o envio fica vazio até a próxima busca.
A coluna so_gratis marca anúncios só com itens grátis: neles o preco_sugerido é o preço atual.
"""
import argparse
import glob
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from app.ferramentas.comum import ml
from app.ferramentas.comum.ml import BASE
from app.ferramentas.comum.env import margem_meta, partes_meta
from app.ferramentas.comum.tabela import APELIDOS, PRECOS, Tabela, carregar_apelidos, carregar_precos, linhas
from app.ferramentas.margem.coleta import abrir_db, custo_envio, taxa_de, tipo_de

DIR = BASE / 'margem'  # dados da margem
SAIDAS = DIR / 'saidas'
DESCONTO = 0.15     # desconto do fornecedor
TOLERANCIA = 0.001  # fica destacado fora de META ± TOLERANCIA (0,1 p.p.)
DEGRAUS = (19, 49, 79, 100, 120, 150, 200)  # preços em que o ML muda o custo de envio (e às vezes a tarifa)
FRETE_GRATIS_DESDE = 79  # a partir daqui o frete grátis é obrigatório
JANELA = 0.12  # sugerido até 12% acima de um degrau: confere se a faixa de baixo também dá a margem


def sugerido(preco, taxa, adc, frete, custo_desc, meta, gratis):
    """Preço que dá a margem alvo total com a taxa, adc e frete atuais (mesma conta da fórmula da planilha)."""
    if gratis:
        return preco
    return round((adc + frete + custo_desc) / (1 - taxa - meta), 2)


def faixa(preco):
    """Índice da faixa de preço: 0 abaixo do primeiro degrau, len(DEGRAUS) a partir do último."""
    return sum(preco >= d for d in DEGRAUS)


def limites(k):
    """(de, até) da faixa k: de <= preço < até."""
    return (DEGRAUS[k - 1] if k > 0 else 0.0), (DEGRAUS[k] if k < len(DEGRAUS) else float('inf'))


def referencia(k):
    """Preço usado para perguntar ao ML a tarifa e o envio da faixa k (vale para a faixa toda)."""
    de, ate = limites(k)
    return de if k > 0 else round(ate - 0.01, 2)


def sugerido_faixas(preco, taxa, envio, custo_desc, meta, consulta):
    """Menor preço que dá a margem alvo com a tarifa e o envio (adc + frete) da faixa desse preço.

    taxa e envio são os do preço atual; consulta(k) devolve (taxa, envio) de outra faixa k e só é chamada
    quando a conta passa por ela. Devolve (preço, taxa, envio, piso) ou None se nenhuma faixa dá a margem;
    piso é o degrau quando o preço ficou nele (a conta da faixa dava menos que o começo dela), senão 0."""
    dados = {faixa(preco): (taxa, envio)}

    def da(k):
        if k not in dados:
            dados[k] = consulta(k)
        return dados[k]

    def conta(t, e):
        return round((e + custo_desc) / (1 - t - meta), 2) if 1 - t - meta > 0 else float('inf')

    s0 = conta(taxa, envio)
    k0 = min(faixa(s0), len(DEGRAUS))
    fila = [k0]
    if k0 > 0 and s0 < limites(k0)[0] * (1 + JANELA):
        fila.append(k0 - 1)  # logo acima de um degrau: a faixa de baixo pode dar um preço menor
    vistos, opcoes = set(), []
    while fila:
        k = fila.pop()
        if k in vistos or not 0 <= k <= len(DEGRAUS):
            continue
        vistos.add(k)
        t, e = da(k)
        s = conta(t, e)
        de, ate = limites(k)
        p = max(s, de)
        if p < ate:
            opcoes.append((p, t, e, de if s < de else 0))
        if s >= ate:
            fila.append(k + 1)  # nessa faixa não dá: precisa de um preço maior
        elif s < de:
            fila.append(k - 1)  # a conta caiu abaixo da faixa: a de baixo pode dar
    return min(opcoes) if opcoes else None


class Faixas:
    """Tarifa e envio dos anúncios em outras faixas de preço, perguntados ao ML só quando precisa.
    Fica guardado no banco da busca (margem.db ou teste.db): taxas_preco e envio_preco."""

    def __init__(self, db_path):
        self.db = abrir_db(db_path) if db_path.exists() else None
        self.itens = {} if self.db is None else {
            r['id']: r for r in self.db.execute('SELECT id, category_id, listing_type_id, frete_gratis FROM itens')}
        self._c = self._seller = None
        self.erro = None  # primeira falha do ML: dali em diante fica o jeito antigo
        self.usados = 0

    def cliente(self):
        if self._c is None:
            self._c = ml.MLClient()
            self._seller = ml.read_tokens().get('user_id') or self._c.get('/users/me')['id']
        return self._c

    def envio(self, codigo, preco, gratis):
        row = self.db.execute('SELECT custo FROM envio_preco WHERE id=? AND preco=? AND gratis=?',
                              (codigo, preco, int(gratis))).fetchone()
        if row:
            return row['custo']
        c = self.cliente()
        adc, frete = custo_envio(c, self._seller, codigo, gratis, preco)
        self.db.execute('INSERT OR REPLACE INTO envio_preco VALUES (?, ?, ?, ?)', (codigo, preco, int(gratis), adc + frete))
        self.db.commit()
        return adc + frete

    def consulta(self, codigo):
        """consulta(k) -> (taxa, envio) do anúncio na faixa k, ou None se o anúncio não está no banco."""
        it = self.itens.get(codigo)
        if not it or not it['category_id'] or self.erro:
            return None

        def f(k):
            p = referencia(k)
            # o ML guarda a taxa por preço exato: o preço de referência da faixa vale para todos da categoria
            taxa = taxa_de(self.db, _Preguicoso(self), it['category_id'], it['listing_type_id'], p) / 100
            return taxa, self.envio(codigo, p, bool(it['frete_gratis']) or p >= FRETE_GRATIS_DESDE)
        return f


class _Preguicoso:
    """Cliente que só conecta no ML quando a taxa não está guardada."""

    def __init__(self, faixas):
        self.faixas = faixas

    def get(self, *a, **k):
        return self.faixas.cliente().get(*a, **k)


def simular(tab, sku, taxa, frete, adc, meta, imposto):
    """Preço sugerido de um SKU com a taxa, frete e adc informados (mesma conta da planilha),
    com o custo de cada parte do SKU para conferir."""
    d = tab.detalhe(sku)
    if d['custo'] is not None:
        custo_desc = d['custo'] * (1 - DESCONTO)
        if 1 - taxa - meta <= 0:
            raise ValueError('Taxa + margem alvo passam de 100%: não há preço que dê a margem')
        p = sugerido(0, taxa, adc, frete, custo_desc, meta, False)
        recebe = p * (1 - taxa) - adc - frete
        lucro = recebe - custo_desc
        d.update(custo_desc=round(custo_desc, 2), preco_sugerido=p, valor_taxa=round(p * taxa, 2),
                 recebe=round(recebe, 2), lucro=round(lucro, 2), margem=lucro / p if p > 0 else None,
                 imposto=round(p * imposto, 2), lucro_liquido=round(lucro - p * imposto, 2))
    d.update(taxa=taxa, frete=frete, adc=adc, meta=meta, desconto=DESCONTO)
    return d


def tipos_do_banco():
    """codigo -> Clássico/Premium pelo margem.db, para coletas exportadas antes da coluna tipo."""
    db_path = DIR / 'data' / 'margem.db'
    if not db_path.exists():
        return {}
    try:
        db = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
        tipos = {i: tipo_de(t) for i, t in db.execute('SELECT id, listing_type_id FROM itens')}
        db.close()
    except sqlite3.Error:
        return {}
    return tipos


def calcular(coleta, tab, meta, imposto, faixas=None):
    """Linhas da coleta com custo, margem e preços sugeridos já calculados (o que as fórmulas dão).
    preco_sugerido é pela faixa de preço quando faixas (Faixas) vem; preco_sugerido_simples, sempre o antigo."""
    saida = []
    do_banco = None
    for r in linhas(coleta):
        codigo, sku, titulo, status, preco, taxa, adc, frete = r[:8]
        tipo, envio = (list(r[8:10]) + [None, None])[:2]
        if not tipo:
            do_banco = tipos_do_banco() if do_banco is None else do_banco
            tipo = do_banco.get(codigo, '')
        preco, taxa, adc, frete = (float(x or 0) for x in (preco, taxa, adc, frete))
        custo, como, _ = tab.custo(sku)
        gratis = tab.so_gratis(sku)
        linha = {'codigo': codigo, 'sku': sku or '', 'titulo': titulo or '', 'status': status or '',
                 'so_gratis': gratis, 'preco': preco, 'taxa': taxa, 'adc': adc, 'frete': frete,
                 'custo': custo, 'como': como, 'tipo': tipo or '', 'envio': envio or ''}
        if custo is not None:
            custo_desc = custo * (1 - DESCONTO)
            lucro = preco * (1 - taxa) - adc - frete - custo_desc  # antes do imposto
            valor_imposto = preco * imposto
            simples = sugerido(preco, taxa, adc, frete, custo_desc, meta, gratis)
            sug, taxa_sug, envio_sug, piso = simples, taxa, adc + frete, 0
            consulta = None if gratis or faixas is None else faixas.consulta(codigo)
            if consulta:
                try:
                    r_faixa = sugerido_faixas(preco, taxa, adc + frete, custo_desc, meta, consulta)
                except (ml.MLError, OSError) as e:  # sem ML: fica o jeito antigo
                    faixas.erro, r_faixa = f'{codigo}: {e}', None
                if r_faixa:
                    sug, taxa_sug, envio_sug, piso = r_faixa
                    faixas.usados += sug != simples
            linha.update(
                custo_desc=round(custo_desc, 2), lucro=round(lucro, 2),
                imposto=round(valor_imposto, 2), lucro_liquido=round(lucro - valor_imposto, 2),
                margem=lucro / preco if preco > 0 else None,
                preco_sugerido=sug, diferenca=round(sug - preco, 2),
                diferenca_pct=abs(sug - preco) / preco if preco > 0 else None,
                taxa_sug=taxa_sug, envio_sug=round(envio_sug, 2), piso_sug=piso,
                preco_sugerido_simples=simples, diferenca_simples=round(simples - preco, 2),
                diferenca_pct_simples=abs(simples - preco) / preco if preco > 0 else None)
        saida.append(linha)
    return saida


def planilha(dados, meta, imposto, arq, faixas=True):
    """faixas=True: preco_sugerido pela faixa de preço (colunas U a W com a taxa, o envio e o piso da faixa);
    False: o jeito antigo, com a taxa, adc e frete do preço atual."""
    wb = Workbook()
    ws = wb.active
    ws.title = 'margem'
    # A codigo, B sku, C titulo, D status, E so_gratis, F preco, G taxa, H adc, I frete, J custo,
    # K custo_desc, L lucro, M margem, N imposto, O lucro_liquido, P preco_sugerido, Q diferenca, R diferenca_pct,
    # S tipo, T envio [, U taxa_sug, V envio_sug, W piso_sug]
    cab = ['codigo', 'sku', 'titulo', 'status', 'so_gratis', 'preco', 'taxa', 'adc', 'frete', 'custo',
           'custo_desc', 'lucro', 'margem', 'imposto', 'lucro_liquido', 'preco_sugerido', 'diferenca', 'diferenca_pct',
           'tipo', 'envio'] + (['taxa_sug', 'envio_sug', 'piso_sug'] if faixas else [])
    ws.append(cab)
    for n, d in enumerate(dados, start=2):
        tem = d['custo'] is not None
        if not tem:
            formula_sug = None
        elif faixas:
            # menor preço que dá a margem alvo com a taxa e o envio da faixa desse preço (U e V); se a conta
            # cair abaixo do começo da faixa, fica no degrau (W)
            formula_sug = f'=IF(E{n}="sim",F{n},MAX(W{n},ROUND((V{n}+K{n})/(1-U{n}-{meta}),2)))'
        else:
            # preço que dá a margem alvo (lucro + gordura + imposto) com a taxa, adc e frete atuais:
            # P*(1-taxa) - adc - frete - custo_desc = META*P  ->  P = (adc+frete+custo_desc)/(1-taxa-META)
            # anúncio só com itens grátis: a margem não importa, mantém o preço atual
            formula_sug = f'=IF(E{n}="sim",F{n},ROUND((H{n}+I{n}+K{n})/(1-G{n}-{meta}),2))'
        extra = [d.get('taxa_sug', d['taxa']), d.get('envio_sug', d['adc'] + d['frete']), d.get('piso_sug', 0)] \
            if faixas and tem else []
        ws.append([
            d['codigo'], d['sku'], d['titulo'], d['status'], 'sim' if d['so_gratis'] else 'não',
            d['preco'], d['taxa'], d['adc'], d['frete'],
            d['custo'],
            f'=J{n}*(1-{DESCONTO})' if tem else None,
            f'=F{n}*(1-G{n})-H{n}-I{n}-K{n}' if tem else None,  # lucro antes do imposto
            f'=IF(F{n}>0,L{n}/F{n},"")' if tem else None,
            f'=F{n}*{imposto}' if tem else None,  # imposto sobre o preço de venda
            f'=L{n}-N{n}' if tem else None,  # lucro líquido
            formula_sug,
            f'=P{n}-F{n}' if tem else None,  # preco_sugerido - preco
            f'=IF(F{n}>0,ABS(Q{n})/F{n},"")' if tem else None,  # |diferenca| / preco
            d['tipo'], d['envio'], *extra,
        ])

    ult = ws.max_row
    for cel in ws[1]:
        cel.font = Font(bold=True)
    for row in ws.iter_rows(min_row=2):
        # preco, adc, frete, custo, custo_desc, lucro, imposto, lucro_liquido, preco_sugerido, diferenca
        for i in (5, 7, 8, 9, 10, 11, 13, 14, 15, 16):
            row[i].number_format = '#,##0.00'
        row[6].number_format = '0%'
        row[12].number_format = '0.00%'
        row[17].number_format = '0.00%'
        if faixas:
            row[20].number_format = '0.0%'
            row[21].number_format = row[22].number_format = '#,##0.00'
    for i, w in enumerate([16, 22, 50, 9, 10, 11, 7, 9, 9, 11, 11, 11, 9, 10, 13, 14, 11, 13, 10, 9, 9, 10, 9], 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = 'C2'
    ws.auto_filter.ref = ws.dimensions
    vermelho = PatternFill('solid', start_color='F8CBAD')
    amarelo = PatternFill('solid', start_color='FFE699')
    # destaca margem fora do alvo, menos nos anúncios só com itens grátis (lá a margem não importa)
    ws.conditional_formatting.add(f'M2:M{ult}', FormulaRule(
        formula=[f'AND($E2<>"sim",ISNUMBER(M2),M2<{meta - TOLERANCIA})'], fill=vermelho))
    ws.conditional_formatting.add(f'M2:M{ult}', FormulaRule(
        formula=[f'AND($E2<>"sim",ISNUMBER(M2),M2>{meta + TOLERANCIA})'], fill=amarelo))
    wb.save(arq)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--coleta', help='planilha da coleta (padrão: a mais recente em saidas/margem-*.xlsx)')
    ap.add_argument('--precos', default=str(PRECOS))
    ap.add_argument('--apelidos', default=str(APELIDOS))
    args = ap.parse_args()

    coleta = args.coleta or max(glob.glob(str(SAIDAS / 'margem-*.xlsx')), default=None)
    if not coleta:
        raise SystemExit('Nenhuma coleta em margem/saidas/: rode antes  python -m app.ferramentas.margem.coleta')
    partes = partes_meta()
    meta, imposto = margem_meta(), partes['imposto']
    tab = Tabela(carregar_precos(args.precos), carregar_apelidos(Path(args.apelidos)))
    print(f'Coleta: {coleta}\nPreços: {len(tab.exato)} SKUs | apelidos: {len(tab.apelidos)} | '
          f'margem alvo: {meta * 100:g}% (lucro {partes["lucro"] * 100:g}% + gordura {partes["gordura"] * 100:g}% '
          f'+ imposto {imposto * 100:g}%)')

    teste = Path(coleta).name.startswith('teste')
    faixas = Faixas(DIR / 'data' / ('teste.db' if teste else 'margem.db'))
    dados = calcular(coleta, tab, meta, imposto, faixas)
    if faixas.erro:
        print(f'Sem a tarifa e o envio de outras faixas no ML ({faixas.erro}): '
              'daí em diante o sugerido ficou do jeito antigo')
    print(f'Sugerido pela faixa de preço: {faixas.usados} anúncios diferentes do jeito antigo'
          + (f' | {faixas._c.contagem["requisicoes"]} requisições ao ML' if faixas._c else ''))
    cont = {'com custo': 0, 'sem custo': 0, 'só grátis': 0}
    sem_custo = []
    for d in dados:
        cont['com custo' if d['custo'] is not None else 'sem custo'] += 1
        cont['só grátis'] += d['so_gratis']
        if d['custo'] is None:
            sem_custo.append(f'{d["codigo"]} {d["sku"]}: {d["como"]}')

    SAIDAS.mkdir(parents=True, exist_ok=True)
    sufixo = f'{"-teste" if teste else ""}-{datetime.now():%Y-%m-%d_%H%M}.xlsx'
    arq, arq_simples = SAIDAS / f'custo{sufixo}', SAIDAS / f'custo_simples{sufixo}'
    planilha(dados, meta, imposto, arq)
    planilha(dados, meta, imposto, arq_simples, faixas=False)
    resumo = {
        'gerado': datetime.now().isoformat(timespec='seconds'),
        'coleta': Path(coleta).name,
        'coleta_data': datetime.fromtimestamp(os.path.getmtime(coleta)).isoformat(timespec='seconds'),
        'planilha': arq.name, 'planilha_simples': arq_simples.name, 'aviso_faixas': faixas.erro, 'meta': meta, 'partes': partes, 'imposto': imposto, 'tolerancia': TOLERANCIA,
        'desconto': DESCONTO, 'contagem': cont, 'linhas': dados,
    }
    arq.with_suffix('.json').write_text(json.dumps(resumo, ensure_ascii=False), encoding='utf-8')
    print(f'Com custo: {cont["com custo"]} | sem custo: {cont["sem custo"]} | só itens grátis: {cont["só grátis"]}')
    for s in sem_custo:  # a planilha não diz o motivo, então fica aqui
        print('  sem custo:', s)
    print(f'Planilha: {arq}')


if __name__ == '__main__':
    main()
