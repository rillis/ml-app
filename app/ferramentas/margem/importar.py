"""Importa o CSV da extensão do Chrome (anúncios lidos no painel do ML) na última busca, sem chamar o ML.

Uso:  python -m app.ferramentas.margem.importar --id <id do arquivo recebido pelo site>

Compara preço, tarifa e custo de envio do CSV com a última busca e grava as diferenças como se cada anúncio
fosse editado à mão (editar.py): o valor do CSV sempre vence, mesmo sobre uma edição à mão. Campo vazio no CSV
não muda nada. O próximo "Atualizar margens" busca de novo no ML e desfaz a importação, como nas edições à mão.

Colunas usadas: codigo, preco, tarifa (R$), frete_gratis (sim/não) e custo_envio (R$). Com frete grátis o custo
de envio é o frete; sem, é o adc.
"""
import argparse
import csv
import hashlib
import io
import json
import re
import sqlite3
import sys

from app.ferramentas.comum import ml
from app.ferramentas.comum.ml import BASE
from app.ferramentas.margem.coleta import DADOS, abrir_db, agora, exportar, meta, setup_log
from app.ferramentas.margem.editar import CAMPOS, anotar, gravar

RECEBIDO = BASE / 'data' / 'importar-painel.csv'  # último CSV enviado pelo site
DIVERGENTE = BASE / 'data' / 'frete-divergente.json'
COLUNAS = ('codigo', 'preco', 'tarifa', 'frete_gratis', 'custo_envio')
MAXIMOS = {'preco': 100000, 'taxa': 60, 'frete': 10000, 'adc': 10000}  # os mesmos da edição à mão


class Falha(Exception):
    pass


def numero(texto):
    """"1.234,56" -> 1234.56; vazio ou "-" -> None. Levanta ValueError se não for número."""
    t = re.sub(r'R\$|\s', '', texto or '')
    if t in ('', '-', '--'):
        return None
    if ',' in t:
        t = t.replace('.', '').replace(',', '.')
    elif re.fullmatch(r'\d{1,3}(\.\d{3})+', t):  # 1.234 é milhar
        t = t.replace('.', '')
    if not re.fullmatch(r'\d+(\.\d+)?', t):
        raise ValueError(texto)
    return float(t)


def percentual(tarifa, preco):
    """Tarifa em R$ -> %, com o menor número de casas que ainda dá o mesmo valor em centavos (14,82 de 123,46 = 12%)."""
    exato = tarifa / preco * 100
    for casas in (0, 1, 2, 3):
        p = round(exato, casas)
        if abs(round(preco * p / 100, 2) - tarifa) < 0.005:
            return p
    return round(exato, 4)


def ler_csv(dados):
    """(linhas por código, problemas) do conteúdo do arquivo."""
    try:
        texto = dados.decode('utf-8-sig')
    except UnicodeDecodeError:
        texto = dados.decode('cp1252', 'replace')
    cab = texto.split('\n', 1)[0]
    leitor = csv.DictReader(io.StringIO(texto, newline=''), delimiter=';' if ';' in cab else ',')
    faltam = [c for c in COLUNAS if c not in (leitor.fieldnames or [])]
    if faltam:
        raise Falha(f'Não parece o CSV da extensão: falta a coluna {", ".join(faltam)}')
    linhas, problemas = {}, []
    for r in leitor:
        codigo = (r['codigo'] or '').strip().upper()
        if not re.fullmatch(r'MLB\d+', codigo):
            problemas.append({'codigo': codigo or '(vazio)', 'motivo': 'código inválido'})
            continue
        lido, motivos = {}, []
        for k in ('preco', 'tarifa', 'custo_envio'):
            try:
                lido[k] = numero(r[k])
                if lido[k] is None:
                    motivos.append(f'{k} vazio')
            except ValueError:
                lido[k] = None
                motivos.append(f'{k} ilegível ({r[k]})')
        gratis = (r['frete_gratis'] or '').strip().lower()
        lido['gratis'] = {'sim': True, 'não': False, 'nao': False}.get(gratis)
        if lido['gratis'] is None:
            motivos.append('frete_gratis sem sim/não')
        if lido['preco'] is not None and not 0 < lido['preco'] <= MAXIMOS['preco']:
            lido['preco'] = None
            motivos.append('preco fora do limite')
        if motivos:
            problemas.append({'codigo': codigo, 'motivo': ', '.join(motivos)})
        linhas[codigo] = lido
    if not linhas:
        raise Falha('Nenhum anúncio no CSV')
    return linhas, problemas


def valores(lido, atual):
    """Os campos da edição à mão (preco, taxa em %, adc, frete) que o CSV muda no anúncio."""
    novos = {}
    if lido['preco'] is not None:
        novos['preco'] = lido['preco']
        # a % guardada já dá essa tarifa (1 centavo de arredondamento): não mexe
        if lido['tarifa'] is not None and abs(lido['preco'] * atual['taxa'] / 100 - lido['tarifa']) > 0.011:
            novos['taxa'] = percentual(lido['tarifa'], lido['preco'])
    if lido['custo_envio'] is not None and lido['gratis'] is not None:
        novos['frete'], novos['adc'] = (lido['custo_envio'], 0.0) if lido['gratis'] else (0.0, lido['custo_envio'])
    return {k: v for k, v in novos.items() if abs(v - atual[k]) > 0.00001}


def comparar(db, dados):
    """Diferenças entre o CSV e a última busca. Não grava nada."""
    if meta(db, 'concluida') != '1':
        raise Falha('A última busca parou no meio: continue ela antes de importar.')
    linhas, problemas = ler_csv(dados)
    itens = {r['id']: r for r in db.execute('SELECT id, sku, titulo, preco, taxa, adc, frete FROM itens WHERE ok=1')}
    mudancas, fora = [], []
    for codigo, lido in linhas.items():
        it = itens.get(codigo)
        if it is None:
            fora.append(codigo)
            continue
        novos = valores(lido, it)
        acima = [k for k, v in novos.items() if v > MAXIMOS[k]]
        if acima:
            problemas.append({'codigo': codigo, 'motivo': f'{", ".join(acima)} fora do limite (não importado)'})
            continue
        if novos:
            antes = {k: it[k] for k in CAMPOS}
            mudancas.append({'item': codigo, 'sku': it['sku'] or '', 'titulo': it['titulo'] or '',
                             'antes': antes, 'depois': {**antes, **novos}, 'novos': novos})
    return {'id': hashlib.sha256(dados).hexdigest()[:16], 'total': len(linhas), 'mudancas': mudancas, 'fora': fora,
            'problemas': problemas, 'sem_csv': len(itens.keys() - linhas.keys())}


def previa(dados):
    """Guarda o CSV recebido e devolve as diferenças, para o site mostrar antes de gravar."""
    path = DADOS / 'margem.db'
    if not path.exists():
        raise Falha('Ainda não há uma busca: use Atualizar margens primeiro.')
    db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    try:
        r = comparar(db, dados)
    finally:
        db.close()
    RECEBIDO.parent.mkdir(parents=True, exist_ok=True)
    RECEBIDO.write_bytes(dados)
    return r


def atualizar_divergentes(linhas):
    """O aviso de frete divergente dos anúncios que já estão na lista passa a usar o valor do CSV."""
    try:
        lista = json.loads(DIVERGENTE.read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        return
    mudou = False
    for d in lista if isinstance(lista, list) else []:
        lido = linhas.get(d.get('codigo')) if isinstance(d, dict) else None
        if not lido or lido['custo_envio'] is None or lido['gratis'] is None:
            continue
        novo = {'campo': 'frete' if lido['gratis'] else 'adc', 'painel': lido['custo_envio']}
        if any(d.get(k) != v for k, v in novo.items()):
            d.update(novo, conferido=agora()[:10])
            mudou = True
    if mudou:
        DIVERGENTE.write_text(json.dumps(lista, ensure_ascii=False, indent=1), encoding='utf-8')


def aplicar(dados):
    db = abrir_db(DADOS / 'margem.db')
    try:
        r = comparar(db, dados)
    except Falha as e:
        raise SystemExit(str(e)) from None
    if not r['mudancas']:
        raise SystemExit('Nada mudou: a última busca já está igual ao CSV.')
    feitas = [gravar(db, m['item'], m['novos'], origem='csv') for m in r['mudancas']]
    db.commit()  # tudo ou nada
    anotar(feitas)
    atualizar_divergentes(ler_csv(dados)[0])
    print(f'{len(feitas)} anúncios alterados pelo CSV')
    exportar(db, 'margem')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--id', required=True)
    args = ap.parse_args()
    if not RECEBIDO.exists() or not (DADOS / 'margem.db').exists():
        raise SystemExit('Envie o CSV de novo.')
    dados = RECEBIDO.read_bytes()
    if hashlib.sha256(dados).hexdigest()[:16] != args.id:
        raise SystemExit('Outro CSV foi enviado depois deste: envie o arquivo de novo.')
    setup_log()
    trava = ml.travar_busca()  # noqa: F841 (o margem.db é o mesmo da busca)
    aplicar(dados)


if __name__ == '__main__':
    sys.exit(main())
