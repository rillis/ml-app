"""Ajustes das ferramentas: variáveis do .env com o que foi salvo pelo site (config.json) por cima."""
import json
import os

from app.ferramentas.comum.ml import CONFIG, load_env as ler_env  # noqa: F401 (ler_env é usado por quem importa daqui)


def gravar_env(chave, valor):
    """Grava um ajuste (CHAVE=valor) no config.json, sem mexer nos outros."""
    try:
        dados = json.loads(CONFIG.read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        dados = {}
    dados[chave] = valor
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix('.tmp')
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    os.replace(tmp, CONFIG)


def ler_pct(env=None, chave='MARGEM_LUCRO', padrao='0'):
    return float(((env or ler_env()).get(chave) or padrao).replace(',', '.'))


# A margem alvo é a soma de três partes, todas sobre o preço de venda
PARTES_META = {'lucro': ('MARGEM_LUCRO', '0.095'), 'gordura': ('MARGEM_GORDURA', '0.005'),
               'imposto': ('MARGEM_IMPOSTO', '0.08')}


def partes_meta(env=None):
    """{'lucro': 0.095, 'gordura': 0.005, 'imposto': 0.0795}: as partes da margem alvo."""
    env = env or ler_env()
    return {nome: ler_pct(env, chave, padrao) for nome, (chave, padrao) in PARTES_META.items()}


def margem_meta(env=None):
    """Margem alvo total = lucro + gordura + imposto."""
    return round(sum(partes_meta(env).values()), 6)
