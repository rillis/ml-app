"""Linha de comando da cópia do ML: python -m app.vendas [--carga | --extintos]. Imprime o resultado em JSON."""
import json
import logging
import sys

from app import vendas

if __name__ == '__main__':
    logging.basicConfig(level=logging.WARNING, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    try:
        if '--extintos' in sys.argv:
            resultado = vendas.conferir_extintos()
        else:
            resultado = vendas.atualizar(carga='--carga' in sys.argv)
    except Exception as e:
        print(f'Erro: {e}', file=sys.stderr)
        sys.exit(1)
    print(json.dumps(resultado, ensure_ascii=False))
