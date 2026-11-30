"""Aviso dos boletos no Discord, separado por nível de alerta.

O agendador do worker roda às 08:00 (envio normal) e às 14:00 (lembrete: só envia se houver boleto Crítico).
Para testar sem enviar:  python -m app.boletos.alerta --dry-run [--lembrete] [--limite 2]
"""

import argparse
import json
import logging

from app import config, db, discord
from app.boletos import regras

LINK_BOLETOS = config.PAINEL_URL + "/boletos/"
log = logging.getLogger("boletos")

# Níveis do mais grave para o menos grave. A regra fica em app/boletos/regras.py.
# As cores são as do Tailwind usadas na tabela (red/orange/yellow-500).
NIVEIS = [
    {
        "id": "critico",
        "titulo": "🔴 CRÍTICO",
        "cor": 0xEF4444,
        "cargo": config.BOLETOS_CARGO_CRITICO,
    },
    {
        "id": "urgente",
        "titulo": "🟠 URGENTE",
        "cor": 0xF97316,
        "cargo": config.BOLETOS_CARGO_URGENTE,
    },
    {
        "id": "atencao",
        "titulo": "🟡 ATENÇÃO",
        "cor": 0xEAB308,
        "cargo": config.BOLETOS_CARGO_ATENCAO,
    },
]

# Limites do Discord: 4096 caracteres por embed e 6000 somando todos.
# 1700 por nível deixa folga para os três níveis, títulos e o embed do link.
LIMITE_DESCRICAO = 1700


def get_connection():
    return db._abrir("ml_boletos")


def calcular_vencimento_real(data_base, feriados):
    return regras.vencimento_real(data_base, feriados)


def classificar(agendado, dias):
    """Nível de alerta de um boleto não pago (None = não vai para o Discord)."""
    n = regras.nivel(False, agendado, dias)
    return None if n == "ok" else n


def buscar_dados():
    conn = get_connection()

    try:
        cursor = conn.cursor()

        cursor.execute("""
            SELECT *
            FROM boletos
            WHERE deleted_at IS NULL
              AND pago = 0
        """)
        boletos = cursor.fetchall()

        cursor.execute("SELECT data FROM feriados")
        feriados = {row["data"] for row in cursor.fetchall()}

        return boletos, feriados

    finally:
        conn.close()


def formatar_valor(valor):
    if valor is None:
        return "Não informado"

    return (
        f"R$ {valor:,.2f}"
        .replace(",", "X")
        .replace(".", ",")
        .replace("X", ".")
    )


def texto_prazo(dias):
    if dias < 0:
        atraso = abs(dias)
        return f"venceu há {atraso} {'dia' if atraso == 1 else 'dias'}"
    if dias == 0:
        return "vence hoje"
    if dias == 1:
        return "vence amanhã"
    return f"vence em {dias} dias"


def texto_acao(nivel, agendado):
    if nivel == "critico":
        return "Confirme o pagamento." if agendado else "Não foi agendado: pague e marque como pago."
    if agendado:
        return "Pagamento agendado para hoje."
    return "É necessário agendar o pagamento."


def formatar_boleto(item):
    boleto = item["boleto"]
    original = boleto["data_vencimento"]
    real = item["vencimento_real"]

    vencimento = f"`{real:%d/%m/%Y}`"
    if real != original:
        vencimento += f" (cadastrado {original:%d/%m})"

    return (
        f"**{boleto['descricao']}** · `{formatar_valor(boleto['valor'])}`\n"
        f"{vencimento} · **{texto_prazo(item['dias'])}**\n"
        f"↳ {texto_acao(item['nivel'], item['agendado'])}"
    )


def montar_descricao(itens):
    """Junta os boletos sem passar do limite; o que sobrar vira 'e mais N'."""
    partes = []
    tamanho = 0

    for i, item in enumerate(itens):
        texto = formatar_boleto(item)
        resto = len(itens) - i
        reserva = len(f"\n\n… e mais {resto} no painel")

        if tamanho + len(texto) + 2 + reserva > LIMITE_DESCRICAO:
            partes.append(f"… e mais {resto} no painel")
            break

        partes.append(texto)
        tamanho += len(texto) + 2

    return "\n\n".join(partes)


def montar_payload(por_nivel, lembrete=False):
    presentes = [n for n in NIVEIS if por_nivel[n["id"]]]
    if not presentes:
        return None

    embeds = []
    for nivel in presentes:
        itens = por_nivel[nivel["id"]]
        total = sum(float(i["boleto"]["valor"] or 0) for i in itens)
        qtd = len(itens)

        embeds.append({
            "title": (
                f"{nivel['titulo']} — {qtd} {'boleto' if qtd == 1 else 'boletos'}"
                f" · {formatar_valor(total)}"
            ),
            "description": montar_descricao(itens),
            "color": nivel["cor"],
        })

    if config.PAINEL_URL:  # sem o endereço do painel, a mensagem vai sem o link
        embeds.append({
            "title": "🔗 Gerenciar boletos",
            "description": LINK_BOLETOS,
            "url": LINK_BOLETOS,
        })

    # Menção em cascata: o pior nível do dia marca o cargo dele e os dos
    # níveis abaixo. Quem tem só @Urgente é avisado em dias de Urgente ou Crítico.
    pior = NIVEIS.index(presentes[0])
    cargos = [n["cargo"] for n in NIVEIS[pior:] if n["cargo"]]

    cabecalho = "⏰ **Lembrete: ainda há boleto crítico**" if lembrete else "💰 **Controle de boletos**"
    mencoes = " ".join(f"<@&{c}>" for c in cargos)

    return {
        "content": f"{cabecalho}\n{mencoes}".strip(),
        "embeds": embeds,
        "allowed_mentions": {"parse": [], "roles": cargos},
    }


def processar(lembrete=False, dry_run=False, limite=None):
    hoje = regras.hoje()

    boletos, feriados = buscar_dados()
    if limite:
        boletos = boletos[:limite]

    por_nivel = {n["id"]: [] for n in NIVEIS}

    for boleto in boletos:
        vencimento_real = calcular_vencimento_real(boleto["data_vencimento"], feriados)
        dias = (vencimento_real - hoje).days
        agendado = bool(boleto["agendado"])
        nivel = classificar(agendado, dias)

        if nivel:
            por_nivel[nivel].append({
                "boleto": boleto,
                "vencimento_real": vencimento_real,
                "dias": dias,
                "agendado": agendado,
                "nivel": nivel,
            })

    for itens in por_nivel.values():
        itens.sort(key=lambda i: i["dias"])

    resumo = ", ".join(f"{len(v)} {k}" for k, v in por_nivel.items())

    if lembrete and not por_nivel["critico"]:
        log.info(f"lembrete: nenhum crítico, nada enviado ({resumo}).")
        return

    payload = montar_payload(por_nivel, lembrete)
    if payload is None:
        log.info("nenhuma notificação necessária.")
        return

    if dry_run:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return

    if not config.BOLETOS_DISCORD_WEBHOOK:
        log.warning("BOLETOS_DISCORD_WEBHOOK vazio: aviso não enviado (%s).", resumo)
        return

    discord.enviar(config.BOLETOS_DISCORD_WEBHOOK, payload, levantar=True)

    tipo = "lembrete" if lembrete else "envio"
    log.info(f"{tipo} Discord: {resumo}.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%Y-%m-%d %H:%M")
    parser = argparse.ArgumentParser(description="Aviso dos boletos no Discord")
    parser.add_argument("--lembrete", action="store_true", help="só envia se houver boleto crítico")
    parser.add_argument("--dry-run", action="store_true", help="mostra o payload sem enviar")
    parser.add_argument("--limite", type=int, help="usa só os N primeiros boletos")
    args = parser.parse_args()

    processar(lembrete=args.lembrete, dry_run=args.dry_run, limite=args.limite)
