# ml-app

Painel interno da loja do Mercado Livre. Reúne num projeto só o painel (Dash, Projeção, Full, Férias, Boletos, Estoque e Contas), as ferramentas de anúncios (Margem, Simulador, Clonar e Mudança) e a expedição (Etiquetas). Desde 2026-11-30 inclui também os antigos `ml-tools` e `ml-etiquetas-web`.

Fica de fora: o webhook do ML (projeto ml-jrf) e os tokens (projeto ml-tokens). O token do ML vem sempre do ml-tokens (`ML_TOKENS_URL` e `ML_TOKEN_NOME`). O ml-app nunca renova token: num 401, pede o ping do ml-tokens e busca o token de novo.

## Arquitetura

Um container só (`ml-app`), em Python 3.11:

- **Site:** Flask com gunicorn. Cada aba é um blueprint em `app/<aba>/`, com as rotas da página e da API.
- **Worker:** processo à parte no mesmo container. Cuida dos lotes de etiquetas, do alerta de etiquetas pendentes, da limpeza do histórico e do agendador (boletos, cópia das vendas e Férias). Se o site ou o worker cair, o container sai e o Docker reinicia.
- **Barra do topo:** vem do `app/menu.json`, desenhada por `app/templates/_nav.html`.
- **Arquivos estáticos:** `app/static/` (Tailwind, `ui.js`, favicon e os scripts das abas) é servido em `/assets/`. Boletos e Contas têm os seus em `app/<aba>/static/`, servidos em `/<aba>/`.
- **Banco:** MySQL (`DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASS`).
- **Mercado Livre:** um cliente só (`app/ml.py`), com o token do ml-tokens, o ping em 401 e as novas tentativas em 429/5xx. O envio ao Discord também é um só (`app/discord.py`).

Até 2026-11-30 o painel era em PHP. As APIs mantiveram o formato das respostas do PHP, para as telas mudarem o mínimo.

## Abas

A barra do topo fica assim: **Dash**, **Projeção**, **Margem** e **Mudança**, mais os menus **ML** (Férias, Clonar, Boletos, Etiquetas, Full e Estoque) e **Pessoal** (Contas).

| Caminho | O que faz | Banco |
|---|---|---|
| `/dash/` | Painel ao vivo: vendas do dia, etiquetas pendentes, perguntas, reclamações, eventos do webhook, boletos dos próximos 15 dias, saúde do ml-jrf e os tokens do ml-tokens | `ml_jrf`, `ml_boletos` |
| `/projecao/` | Vendas copiadas para o banco: comparativos, faturamento por mês, projeção do mês, Premium × Clássico, cancelamentos, tabela por SKU e anúncios que não existem mais. `/vendas/` redireciona para cá | `ml_vendas` |
| `/margem/` | Custo, margem e preço sugerido de cada anúncio, e o Simulador. A engrenagem ⚙️ abre as tabelas de preço e apelidos e o limite de requisições por segundo | — |
| `/mudanca/` | Mudança em massa por planilha: baixar, editar, comparar e aplicar no ML | — |
| `/clonar/` | Cria a opção de venda que falta (Clássico ↔ Premium) no mesmo produto, pela margem alvo | — |
| `/etiquetas/` | Vendas aguardando NF ou prontas para imprimir. Processa em lote: NF-e, DANFEs, etiquetas e mensagem para o fornecedor | `ml_estoque` (só leitura) |
| `/full/` | Estoque dos anúncios no Full e sugestão de envio | `ml_vendas`, `ml_estoque` |
| `/ferias/` | Modo férias sem pausar anúncios: prazo de disponibilidade com contagem regressiva | `ml_vendas` |
| `/boletos/` | Cadastro de boletos (com leitura de PDF), vencimento ajustado a feriados, QR code da linha digitável e insights (`/boletos/insights/`) | `ml_boletos` |
| `/estoque/` | Estoque local por SKU, com histórico. As sugestões do campo SKU vêm de `app/estoque/skus.csv`. As Etiquetas dão baixa pela mesma API | `ml_estoque` |
| `/contas/` | Contas pessoais mensais, faturas de cartão em PDF, parcelas e assinaturas | `contas_pessoais` |
| `/home/resumo.php` | JSON para os cards da homepage do servidor: boletos por nível, mês das contas salvo e vendas de hoje e do mês | `ml_boletos`, `contas_pessoais`, `ml_vendas` |
| `/saude` | Saúde do site e do worker (usada pela homepage e pelo healthcheck) | — |

Endereços antigos da Margem (`/margem/#clonar` e `/margem/#mudanca`) levam para as abas novas.

## Dash (`/dash/`)

A tela pede à API (`/dash/api/`) dois blocos separados:

- **Banco** (`banco`, a cada 30 s): eventos, vendas do dia, boletos e a fila do webhook.
- **ML** (`ml`, a cada 2 min): perguntas sem resposta, reclamações abertas e o resumo das etiquetas (a mesma lista da aba Etiquetas). Quando chega um evento novo pelo webhook, a tela pede esse bloco na hora. O resultado fica em cache por 100 s, para várias abas abertas não repetirem as consultas.
- O card de etiquetas só fica vermelho em dia útil até as 18h. Em fim de semana, feriado (tabela `ml_boletos.feriados`) ou depois das 18h, fica verde, com o aviso "fora do expediente".

O cache do bloco do ML fica em `data/dash-ml.json`. Para ler o ML na hora, sem o cache:

```bash
docker exec ml-app python -c "from app.dash import ml; print(ml.dados(forcar=True))"
```

## Projeção (`/projecao/`)

A API do ML só devolve os pedidos dos últimos 12 meses, então o módulo guarda uma cópia no banco `ml_vendas`: um registro por pedido (com o JSON completo do ML na coluna `bruto`) e um por item.

A cópia fica em `app/vendas/` (pedidos, estoque Full e anúncios extintos), sem tela própria: a Projeção e o Full leem as tabelas e os dois botões **Atualizar** chamam a mesma cópia. Ela busca no ML só o que mudou desde a última vez (`order.date_last_updated`, com 1 h de folga) e grava por cima, pelo id do pedido. Assim entram as vendas novas e as antigas que foram canceladas ou mudaram de status. Com o banco vazio, faz a carga a partir de `VENDAS_INICIO` (padrão `2025-12-01`). O agendador do worker roda o mesmo Atualizar todo dia às 23:55, para a foto do estoque Full fechar com o estoque do fim do dia. Duas cópias nunca rodam juntas (trava `ml_vendas_sync` no MySQL).

- **Dias úteis:** a comparação começa no mesmo dia do período anterior e vai até juntar a mesma quantidade de dias úteis do período atual. Fins de semana e feriados (`ml_boletos.feriados`) não contam.
- **Projeção do mês atual:** média de três métodos, todos com os dias completos até ontem: perfil da semana (peso de cada dia nas 8 semanas antes do mês), ritmo dos últimos 28 dias e ritmo dos últimos 7 dias. Feriado conta como domingo. O que falta é dividido entre Full e normal pelo mix do mês. A faixa (±) é o erro médio da média dos três métodos em fev–out/2026 (`ERRO_PROJECAO` em `app/templates/projecao.html`).
- **Evolução da projeção do mês:** não segue os filtros. Mostra o acumulado do mês atual, o mês anterior inteiro e uma linha de projeção por dia, refeita como se fosse a manhã daquele dia.
- **Full ou normal:** vem de `order_items[].stock.node_id` (armazém do ML, como `BRSP02`, é Full). Pedidos de antes de 2026-07 não trazem esse campo, e para eles a cópia consulta o envio (`/shipments`).
- **Anúncios que não existem mais:** uma vez por dia, o Atualizar lista todos os anúncios do vendedor. Anúncio que vendeu e não está na lista foi encerrado ou apagado. Para cada um, guarda os anúncios de hoje com o mesmo SKU em `anuncios_extintos`. A tabela esconde quem já tem substituto ativo do mesmo tipo. O botão **Conferir agora** refaz só essa parte.

```bash
docker exec ml-app python -m app.vendas              # o mesmo que o botão Atualizar
docker exec ml-app python -m app.vendas --carga      # refaz os pedidos desde VENDAS_INICIO, sem apagar nada
docker exec ml-app python -m app.vendas --extintos   # só os anúncios que não existem mais
mysql < sql/ml_vendas.sql                                                # criar o banco
```

## Full (`/full/`)

O Atualizar (o mesmo da Projeção, `app/vendas/full.py`) também busca todos os anúncios Full, ativos e pausados, e o estoque de cada um no ML (`/inventories/{id}/stock/fulfillment`). A tela tem uma linha por anúncio, porque o que vai para o Full fica preso ao anúncio. Anúncios com o mesmo `inventory_id` são calculados juntos, e a quantidade aparece na linha do que mais vende. Cada atualização grava uma foto do estoque do dia em `full_estoque_dia`.

Sugestão por anúncio, com os parâmetros da tela (ciclo, prazo e segurança, guardados no navegador):

- **Venda por dia:** a maior média entre os últimos 30 e 60 dias completos, só das vendas pelo Full daquele anúncio.
- **Enviar até:** o dia em que o estoque entra na margem (prazo + segurança).
- **Sem venda nos últimos 60 dias:** com estoque no Full, "Parar de mandar". Sem estoque, "Mudar para normal".
- **Entra no envio de hoje:** quem não aguenta até o próximo envio. A quantidade cobre prazo + ciclo + segurança.
- **Copiar envio:** por anúncio (`MLB... - 2x`) ou por SKU, abrindo os kits e somando (`ABC-001 - 6x`).

Unidades já enviadas que o ML ainda não recebeu não aparecem na API, então não entram na conta.

**Lote do preço antigo:** o botão "Nova foto" atualiza tudo e guarda, por estoque Full, as unidades disponíveis naquela hora (as indisponíveis ficam de fora, e estoque zerado não entra). Essas unidades são do preço antigo. As vendas pelo Full depois da foto abatem o lote, e o que entra depois é do preço novo. Cada linha mostra quantas restam e quando devem acabar, no ritmo de venda. Quando o lote acaba, a linha fica com "Mudar preço" e vai um aviso ao Discord (`FULL_DISCORD_WEBHOOK`, com o cargo `FULL_DISCORD_CARGO`), uma vez por anúncio. Sem webhook, o aviso sai na primeira conferência depois que ele for configurado. Quando o preço de todos os anúncios do estoque sobe acima do da foto, a linha passa para "preço novo". A conferência roda no fim de cada atualização do estoque Full (botão Atualizar e agendador das 23:55).

**Avisos de estoque:** a cada atualização, a aba compara o estoque com a leitura anterior e lista o que entrou (o total, somando disponível e indisponível, mais o que foi vendido no meio) e o que zerou. Esses avisos ficam só na tela, nos últimos 30 dias.

```bash
mysql < sql/migracoes/2026-11-17-full-estoque.sql
mysql < sql/migracoes/2026-11-18-anuncios-extintos.sql
mysql < sql/migracoes/2026-12-17-full-lote-antigo.sql
```

## Férias (`/ferias/`)

O modo férias do ML pausa os anúncios, e isso derruba a relevância. Esta aba põe prazo de disponibilidade (`MANUFACTURING_TIME`) em todos os anúncios ativos, e o prazo cai 1 por dia. Anúncios pausados ficam de fora. Exemplo: do dia 1 ao dia 10, o prazo é 10 no dia 1, 6 no dia 5 e 1 no dia 10. No dia 11 o prazo sai e as férias terminam.

- Começa hoje (grava na hora) ou num dia futuro (começa na rodada da meia-noite). Máximo de 60 dias contando o início, que é o limite do ML.
- Dá para mudar o dia final, encerrar antes (tira o prazo na hora) ou cancelar as agendadas.
- O prazo é de cada anúncio: os anúncios do mesmo user product (Clássico, Premium, catálogo) recebem o prazo um a um, e o prazo de antes das férias de cada um fica guardado para a volta.
- Produtos ligados a anúncio Full não aceitam prazo: no início das férias o estoque local (depósito do vendedor) deles vai a 0 e só o estoque Full continua vendendo. O Flex não muda nada: anúncio com Flex recebe prazo como os outros (o ML desliga o Flex enquanto houver prazo).
- Na volta, depois de tirar o prazo, todos os produtos recebem o **estoque local da volta** da conta, definido na aba (o Full não muda). Isso vale para os ativos e para os que as férias mexeram (um anúncio zerado que ficou pausado por falta de estoque volta a vender). O "Encerrar agora" faz o mesmo. Sem o estoque da volta definido, a aba não deixa ativar.
- Produto que já tinha prazo fica com o maior dos dois e volta ao prazo original no fim.
- Cada conta do ML tem as suas férias, independentes. As contas são os tokens do ml-tokens, escolhidas no seletor do topo da aba. O mesmo vendedor com dois tokens aparece uma vez só, pelo `ML_TOKEN_NOME`. Conta nova no ml-tokens aparece sozinha na aba.

A rodada (`app/ferias/rodada.py`) roda de hora em hora pelo agendador do worker, no minuto 5, uma por conta com férias em andamento, cada uma com o seu token, e só trabalha quando o prazo do dia ainda não foi gravado. Se algum produto falhar, tenta de novo nas horas seguintes, até 4 rodadas por dia. Os botões da tela (ativar hoje, alterar, encerrar e rodar de novo) disparam a rodada num processo à parte, com a saída em `data/ferias.log`. Cada rodada manda um resumo no Discord (`FERIAS_DISCORD_WEBHOOK`), com o nome da conta no título, e o cargo `FERIAS_DISCORD_MENCAO` só é marcado quando há falha.

```bash
docker exec ml-app python -m app.ferias --conta=<token> --so=MLB0000000001 --hoje=2026-12-01   # teste: grava o prazo só nesses anúncios, sem gravar rodada nem avisar
mysql < sql/migracoes/2026-11-27-ferias.sql
mysql < sql/migracoes/2026-11-30-ferias-contas.sql   # férias por conta (as que já existiam ficam com a conta padrão)
mysql < sql/migracoes/2026-11-30-ferias-estoque.sql  # estoque da volta por conta e estoque local zerado no Full/Flex
mysql < sql/migracoes/2026-12-12-ferias-prazo-por-anuncio.sql  # prazo guardado por anúncio
```

## Margem (`/margem/`)

Tem duas etapas: a **busca** (`app/ferramentas/margem/coleta.py`) traz do ML o preço, a taxa, o custo de envio, o SKU, o título, o status, o tipo e o envio de cada anúncio. O **custo** (`app/ferramentas/margem/custo.py`) cruza a busca com as tabelas e gera a planilha de margem. Ele só chama o ML para o sugerido por faixa (abaixo).

- **Atualizar margens:** busca todos os anúncios e gera a planilha. Se a busca parar, o botão vira **Continuar a atualização**.
- **Só alguns:** busca de novo só os anúncios colados (`MLB123`, `MLB-123` ou `123`) e troca as linhas deles na última busca completa.
- **Anúncios excluídos:** o ML continua listando como inativos (`sub_status` `deleted`). A busca da Margem e a planilha da Mudança deixam esses anúncios de fora; na Margem, o Só alguns com o código também tira o anúncio da lista.
- **Edição à mão (✏️):** corrige preço, tarifa, frete ou adc de um anúncio na última busca, sem chamar o ML. O antes e o depois ficam em `data/ferramentas/data/edicoes-manuais.json`. A próxima busca desfaz a edição.
- **Frete divergente (ícone "i"):** em alguns anúncios o painel do ML calcula o frete com medidas próprias e a API traz outro valor. A lista é mantida à mão em `data/ferramentas/data/frete-divergente.json`:
  ```json
  [{"codigo": "MLB0000000001", "sku": "ABC-001", "campo": "frete", "api": 50.00, "painel": 20.00,
    "medida_ml": "30x20x10 cm, 2,00 kg", "conferido": "2026-01-01", "obs": "opcional"}]
  ```
- **Sugerido por faixa** (caixa ao lado do ⬇️ Planilha, marcada por padrão): o ML muda o custo de envio nos degraus de R$ 19, 49, 79, 100, 120, 150 e 200, e a tarifa também pode mudar (ex.: menor a partir de R$ 150). Marcada, o sugerido é o menor preço que dá a margem alvo com a tarifa e o envio da faixa do próprio sugerido. Quando a conta cai em outra faixa ou até 12% acima de um degrau, o custo pergunta ao ML a tarifa e o envio da outra faixa e guarda no banco da busca, então o próximo Recalcular da mesma busca não pergunta de novo. Desmarcada, a tabela e a planilha mostram o jeito antigo, com a tarifa e o envio do preço atual. Na tabela, o ponto azul ao lado do sugerido marca os anúncios em que os dois jeitos dão preços diferentes.
- **Importar CSV:** lê o CSV da extensão do Chrome (anúncios do painel do ML), mostra as diferenças de preço, tarifa e custo de envio para a última busca e, ao confirmar, grava como edição à mão e recalcula. O valor do CSV substitui o da busca e o editado à mão; campo vazio não muda nada. Não chama a busca nem altera anúncios no ML, e o próximo Atualizar margens desfaz. Colunas usadas: `codigo`, `preco`, `tarifa` (R$), `frete_gratis` (sim: o envio vai em `frete`; não: em `adc`) e `custo_envio`.
- **Recalcular:** gera a planilha de novo com a última busca, depois de trocar uma tabela ou a margem alvo.
- **Margem alvo:** lucro + gordura + imposto, todos sobre o preço de venda.
- **Avançado:** buscar só ativos ou pausados, testar com alguns anúncios, recalcular com uma busca mais antiga e baixar as planilhas geradas.
- **Simulador:** preço sugerido de um SKU com a taxa, o frete e o adc digitados, mostrando o custo de cada parte do SKU. Tem também a conta rápida "taxa em %".

A Margem, o Clonar e a Mudança dividem **uma tarefa por vez** no servidor. A tarefa roda num processo separado e o painel dela aparece nas três abas. Dá para fechar o navegador: a tarefa continua no servidor.

### Tabelas (engrenagem ⚙️)

Ficam em `data/ferramentas/tabelas/`. Trocar uma tabela pelo site guarda a versão anterior em `data/ferramentas/data/tabelas-anteriores/`.

- **`precos.xlsx`:** tabela do fornecedor, com `SKU` e `PRECO` sem o desconto. O desconto de 15% entra no cálculo. Fórmulas simples entre células (`=B390`, `=B439+B394`) são aceitas.
- **`apelidos.xlsx`:** liga SKUs de anúncio que não dá para ligar sozinho. Colunas `sku`, `composicao` e `obs`. A composição pode ser outros SKUs da tabela separados por `+`, `0` para item grátis (custa 0 sozinho e R$ 1 por unidade num kit com item pago) ou outro número, que vira custo fixo.

Como o SKU do anúncio vira SKUs da tabela:

1. Se estiver no `apelidos.xlsx`, usa o apelido.
2. Se o SKU inteiro estiver no `precos.xlsx` (sem diferenciar maiúsculas e espaços), usa esse.
3. Se não, separa por `+` e procura cada peça. A peça pode ter quantidade (`3xABC-001`), diferença só de pontuação (`Abc-xyz01` = `ABC-XYZ-01`) ou barra (`ABC-010.M/F.X` = `ABC-010.M.X` + `ABC-010.F.X`).

Se faltar o preço de alguma peça, o anúncio fica sem custo, e a tela mostra qual peça faltou.

### Planilha de custo

`data/ferramentas/margem/saidas/custo-AAAA-MM-DD_HHMM.xlsx` (sugerido por faixa) e `custo_simples-AAAA-MM-DD_HHMM.xlsx` (jeito antigo), uma linha por anúncio:

| Coluna | O que é |
|---|---|
| `codigo`, `sku`, `titulo`, `status`, `preco`, `taxa`, `adc`, `frete`, `tipo`, `envio` | da busca. `frete` é o custo de envio com frete grátis e `adc` o custo sem frete grátis (um dos dois é 0) |
| `so_gratis` | `sim` se o anúncio só tem itens grátis |
| `custo`, `custo_desc` | soma dos preços do fornecedor, sem e com o desconto de 15% |
| `lucro`, `margem` | preço − taxa − adc − frete − custo_desc, e lucro ÷ preço (vermelho abaixo da meta − 0,1 p.p., amarelo acima da meta + 0,1 p.p.) |
| `imposto`, `lucro_liquido` | preço × `MARGEM_IMPOSTO`, e lucro − imposto |
| `preco_sugerido`, `diferenca`, `diferenca_pct` | preço que dá a margem alvo e a diferença para o preço atual |
| `taxa_sug`, `envio_sug`, `piso_sug` | só na planilha por faixa: tarifa e envio (adc + frete) da faixa do sugerido, e o degrau quando o sugerido parou nele (senão 0) |

Da `custo_desc` em diante são fórmulas: ao corrigir um custo na planilha, o resto recalcula. Na planilha por faixa, a faixa escolhida (`taxa_sug`, `envio_sug`, `piso_sug`) não muda com a fórmula: com um custo muito diferente, use Recalcular. Na planilha simples, o sugerido usa a taxa e o frete do preço atual.

### Linha de comando

```bash
docker exec ml-app python -m app.ferramentas.margem.coleta                  # todos os anúncios (retoma se tiver parado)
docker exec ml-app python -m app.ferramentas.margem.coleta --ids MLB1,MLB2  # teste com alguns anúncios
docker exec ml-app python -m app.ferramentas.margem.coleta --atualizar MLB1,MLB2
docker exec ml-app python -m app.ferramentas.margem.custo                   # custo e margem com a busca mais recente
docker exec ml-app python -m app.ferramentas.margem.editar --item MLB123 --frete 13.85
```

## Mudança (`/mudanca/`)

Baixa os anúncios numa planilha. Você edita e sobe de volta, a tela mostra as diferenças e só grava no ML quando você clica em **Aplicar**.

- **Anotações:** campo livre no topo da página para anotar sobre os SKUs. Salva sozinho enquanto você digita, em `data/ferramentas/data/mudanca/anotacoes.json`.
- **Conta:** escolha a conta do ML (os tokens do ml-tokens, como no Férias). A conta fica guardada no download, e a comparação e o Aplicar usam sempre ela, não a que estiver escolhida na tela. Antes de gravar, confere se o token ainda é do mesmo vendedor.
- **Marca e Modelo:** colunas só de consulta nas duas abas, lidas dos atributos `BRAND` e `MODEL` que o download já traz (sem requisição a mais).
- **Filtros e colunas:** status, tipo e envio escolhem os anúncios. As colunas se dividem entre alteráveis e só consulta. ID (MLB) e Produto sempre vão, e coluna desmarcada não vai para a planilha nem é comparada na volta.
- **Aba Anúncios** (uma linha por anúncio): **Status** (Ativo ↔ Pausado) e **Preço** são editáveis.
- **Aba Produtos** (uma linha por user product): **SKU**, **Estoque local** e **Prazo (dias)** são editáveis e valem para todos os anúncios do produto. O prazo vai até 60 dias, vazio ou 0 tira, e não vale para produto no Full.
- **Planilha livre:** as abas não são protegidas. Dá para criar colunas e linhas de cálculo: a comparação acha as colunas pelo cabeçalho e ignora as que não conhece, as linhas sem ID e o que você mudar em coluna que não se edita.
- **Comparar:** só entra o que mudou em relação ao download. Valor inválido vira erro da linha e não entra. Mudança que não vale para aquela linha (prazo no Full, status em revisão, estoque de anúncio antigo) é ignorada com um aviso, e ID repetido em duas linhas não entra.
- **Aplicar:** relê cada anúncio e pula o que mudou no ML depois do download. Grava preço, SKU e prazo num `PUT /items` por anúncio, o status num `PUT` à parte e o estoque local no depósito do produto (`/user-products/{id}/stock/type/seller_warehouse`, com o `x-version`). Depois relê e confere. O resultado fica em `data/ferramentas/data/mudanca/` e aparece na tela.
- **Histórico:** uma linha por rodada aplicada, com a conta e quantas mudanças foram gravadas, puladas ou deram erro. Passar o mouse no número (ou tocar) abre a lista, com o antes e o depois de cada uma. **Antes** baixa a planilha original, como o site gerou, e **Depois** a planilha editada que foi enviada. Aplicar de novo a mesma planilha cria outra linha.

```bash
docker exec ml-app python -m app.ferramentas.mudanca.baixar [--conta <token>] --status active,paused [--tipo gold_pro] [--envio full]
docker exec ml-app python -m app.ferramentas.mudanca.comparar planilha.xlsx
docker exec ml-app python -m app.ferramentas.mudanca.aplicar --plano <id>
```

## Clonar (`/clonar/`)

Cria a opção de venda que falta (Clássico ↔ Premium) no mesmo produto do ML (user product), pelo preço da margem alvo.

- **Sem par:** anúncio ativo ou pausado sem nenhum anúncio do outro tipo com o mesmo SKU nem no mesmo produto. Anúncio só com itens grátis fica de fora.
- **Criar** (um ou até 20 marcados):
  1. Confere de novo que a outra opção não existe.
  2. Calcula o preço pela tabela, pela tarifa do tipo novo e pelo frete/adc do original.
  3. Cria a opção (`POST /user-products/{id}/items`) no envio normal, com o mesmo estoque do produto.
  4. Relê o anúncio novo a cada 10 s (até 10 vezes) e ajusta o preço até cravar a margem em duas leituras seguidas.
  5. Se a tarifa ou o frete do original mudou e ele saiu da margem, ajusta o preço dele também (em promoção, só avisa).
- **GTIN duplicado:** o ML recusa a opção nova quando o GTIN já está num anúncio seu de outra categoria. **Corrigir GTIN** mostra o plano antes: quem fica com o GTIN (o produto do mesmo domínio do catálogo ou, sem catálogo, o SKU solo) e quem passa a "Meu produto não o tem".
- **Formato de venda:** algumas categorias pedem `UNITS_PER_PACK` sempre que o `SALE_FORMAT` está preenchido. Quando a criação dá esse erro, **Corrigir e tentar de novo** grava os dois campos e cria de novo.
- O andamento fica em `data/ferramentas/data/clonar-andamento.json` e o resultado em `clonar-historico.json` (lista **Criados**). Depois de criar, o novo e o original são atualizados na planilha de margem.

```bash
docker exec ml-app python -m app.ferramentas.clonar.pares                # lista os anúncios sem par (só lê o ML)
docker exec ml-app python -m app.ferramentas.clonar.criar --itens MLB1,MLB2
docker exec ml-app python -m app.ferramentas.clonar.gtin --item MLB123   # plano do GTIN (só lê)
```

## Etiquetas (`/etiquetas/`)

Reúne as vendas do Mercado Envios que aguardam NF-e (`invoice_pending`) ou que já têm etiqueta e não foram impressas (`ready_to_print`). As vendas marcadas são processadas em segundo plano, um lote por vez:

1. Emite uma NF-e por venda pelo Faturador do ML (`POST /users/{id}/invoices/orders`), com os dados fiscais dos anúncios.
2. Acompanha a autorização na SEFAZ e a liberação das etiquetas. Se demorar mais que `ETIQUETAS_AVISO_DEMORA_MIN`, avisa no Discord e continua esperando.
3. Gera os arquivos do lote: `AAAAMMDD-HHMM_Danfe.pdf` (DANFEs em A4) e o PDF das etiquetas 10x15 com o resumo de separação no fim. No modal do resultado, o botão Etiquetas baixa o mesmo PDF sem as páginas de resumo.
4. Monta a mensagem para o fornecedor ("Bom dia! Tudo bem? Segue vendas de hoje: …"), com os tratamentos de SKU, os kits e as quantidades por extenso, e cruza os itens com o estoque de devoluções (`ml_estoque`).

A lista busca os pedidos pagos nos últimos `ETIQUETAS_DIAS_BUSCA` dias pela data do pagamento e separa as vendas em: sem dados fiscais, aguardando NF, gerando NF (NF pedida, em autorização na SEFAZ), aguardando etiqueta (NF autorizada, o ML ainda não liberou a etiqueta), prontas para imprimir e etiquetas a liberar (envio que o ML segura até um dia já informado, que aparece na venda; produto em fabricação não entra, nem Full). As etiquetas a liberar não entram no alerta nem no resumo do Dash, e com alguma delas selecionada os botões Emitir e Processar ficam desligados. O botão Copiar funciona com qualquer seleção: copia as linhas da mensagem do fornecedor (sem a saudação), e nas etiquetas a liberar o dia em que liberam vai no lugar do nome. Cada resumo liga ou desliga a sua categoria na lista (e na seleção); a página abre com todas ligadas, menos as etiquetas a liberar, que também vêm desmarcadas.

No topo fica a escolha da conta (as do ml-tokens). A página sempre abre na conta padrão do ml-app; lista, Emitir, lote e histórico seguem a conta escolhida, e o lote guarda a conta para o worker usar o token dela. O botão Emitir só pede a NF das selecionadas que estão aguardando NF, sem processamento: nenhuma etiqueta é baixada. Uma venda com erro no lote pode ser tentada de novo pelo modal do processamento. O lote também pode ser cancelado ali, antes de começar a baixar os PDFs: as NF-e já pedidas ao ML seguem por lá (não são canceladas), o site só deixa de acompanhar e não baixa os DANFEs nem as etiquetas (que continuam não impressas no ML). As vendas voltam para a lista e o lote fica no histórico como cancelado.

**Lote personalizado:** o botão "Lote personalizado" recebe os códigos das vendas (pacote ou pedido, separados por vírgula), confere cada uma e processa todas num lote só: emite a NF das que ainda não têm e gera as etiquetas de todas juntas, inclusive as já impressas (reimpressão). Vendas já enviadas, do Full ou de outra conta ficam de fora.

O histórico tem uma busca por código da venda, NF ou comprador, que mostra em qual lote a venda saiu.

O estado do lote fica em `data/etiquetas/estado/`. Se o container reiniciar, o lote continua de onde parou. Os lotes dos últimos 30 dias (`ETIQUETAS_HISTORICO_DIAS`) ficam no histórico, com os PDFs e a mensagem, em `data/etiquetas/output/`.

**Alerta no Discord:** em dias úteis (sem fins de semana e feriados nacionais), entre `ETIQUETAS_ALERTA_INICIO` e `ETIQUETAS_ALERTA_FIM`, o worker confere as etiquetas pendentes: sem dados fiscais, aguardando NF e prontas para imprimir (gerando NF e aguardando etiqueta dependem do ML e não entram). Quando passa de `ETIQUETAS_ALERTA_LIMITE`, menciona o cargo com a contagem e o link da aba. Só menciona de novo se entrar venda nova na fila ou depois de `ETIQUETAS_ALERTA_LEMBRETE_MIN`.

## Boletos

### Níveis de alerta

A regra fica em `app/boletos/regras.py` e vale para a tela dos Boletos, a Dash, o resumo da home e o Discord.

| Nível | Quando | Cor |
|---|---|---|
| 🔴 Crítico | vencido (agendado ou não) | `#EF4444` |
| 🟠 Urgente | não agendado, vence em 0 a 3 dias | `#F97316` |
| 🟡 Atenção | não agendado e vence em 4 a 7 dias, ou agendado e vence hoje | `#EAB308` |
| 🔵 Ok | o resto (só na tabela) | `#3B82F6` |

Os dias contam a partir do vencimento real (ajustado a fim de semana e feriado), no fuso America/Sao_Paulo.

### Aviso no Discord

O agendador do worker manda o aviso às **08:00** e, às **14:00**, um lembrete que só sai se ainda houver boleto Crítico. É um embed por nível, na cor dele, com menção em cascata: o pior nível do dia marca o cargo dele e os cargos dos níveis abaixo. Se o container estiver parado na hora, o aviso sai quando ele voltar, até 2 horas depois. O que já rodou no dia fica em `data/agendador.json`.

```bash
docker exec ml-app python -m app.boletos.alerta --dry-run              # mostra o payload sem enviar
docker exec ml-app python -m app.boletos.alerta --dry-run --lembrete
```

## Contas (`/contas/`)

**Faturas de cartão em PDF:** contas marcadas como cartão em **Gerenciar contas** ganham um botão 📄. O PDF é lido no navegador (`app/contas/static/fatura-pdf.js`, com o pdf.js dos Boletos), preenche o valor da fatura e lista as compras parceladas para revisão, com apelido opcional. Bancos com leitor: Nubank, PicPay, Original e Itaú. Banco novo é uma entrada em `BANCOS` no `fatura-pdf.js` e o id em `CARTOES` no `app/contas/rotas.py`. A compra é reconhecida de um mês para o outro por cartão + descrição + número de parcelas + mês da 1ª parcela.

**Assinaturas:** a mesma leitura marca como assinatura os lançamentos que batem com `app/contas/static/assinaturas-conhecidas.js` (Netflix, Spotify, Amazon Prime etc.). Nas faturas seguintes, a cobrança é ligada à assinatura pela descrição e pelo valor. Se só a descrição bater, o valor novo aparece como mudança de preço. Assinatura que não vem na última fatura do cartão aparece como "cancelada?".

```bash
mysql contas_pessoais < sql/migracoes/2026-11-16-faturas-pdf.sql
mysql contas_pessoais < sql/migracoes/2026-11-18-assinaturas.sql
```

## Agendamentos

| Quando | O quê | Onde |
|---|---|---|
| 08:00 e 14:00 | Aviso dos boletos no Discord (`app/boletos/alerta.py`) | agendador do worker (`app/worker.py`) |
| a cada 10 min (dias úteis, na janela) | Alerta de etiquetas pendentes | worker |
| a cada hora | Limpeza do histórico das etiquetas | worker |
| minuto 5 de cada hora | Rodada das Férias (`app/ferias/rodada.py`) | agendador do worker |
| 23:55 | Cópia das vendas (pedidos, estoque Full e extintos) | agendador do worker |

Não há mais agendamentos do ml-app no cron do host: tudo roda no worker.

## Estrutura

```
app/                  Flask e worker (Python)
├── web.py            site: registra as abas, arquivos estáticos e /saude
├── worker.py         lotes e alerta das etiquetas, agendador
├── config.py         configuração geral
├── contas/           aba Contas (pessoal): mês, faturas, parcelas, assinaturas, cadastro e insights
├── dash/             aba Dash: blocos do banco e do ML, fila e logs do ml-jrf
├── db.py             conexão com o MySQL
├── ml.py             cliente da API do Mercado Livre (token do ml-tokens)
├── discord.py        envio ao Discord por webhook
├── menu.json         barra do topo
├── boletos/          aba Boletos, resumo da home, regras dos níveis e aviso no Discord
├── estoque/          aba Estoque
├── etiquetas/        aba Etiquetas: rotas, lote, PDFs, mensagem, alerta
├── ferias/           aba Férias e a rodada do prazo
├── ferramentas/      Margem, Clonar e Mudança: rotas, tarefas e os módulos de cada uma
├── full/             aba Full
├── projecao/         aba Projeção
├── vendas/           cópia do ML no ml_vendas: pedidos, estoque Full e extintos (sem tela)
├── templates/        páginas (base.html e _nav.html)
└── static/           Tailwind, ui.js, favicon e js/ das abas
sql/                  esquemas e migrações do banco
tests/                testes (pytest)
data/                 dados do app, fora do Git: etiquetas/, ferramentas/, agendador.json, dash-ml.json e ferias.log
```

## Configuração

```bash
cp .env.example .env   # e preencha
mkdir -p data
```

O `.env.example` traz todas as variáveis, com comentários. As principais:

- **Banco:** `DB_HOST`, `DB_PORT`, `DB_USER` e `DB_PASS`. `ESTOQUE_DB` e `DB_SSL_CA` para o estoque de devoluções das Etiquetas.
- **Token do ML:** `ML_TOKENS_URL` e `ML_TOKEN_NOME`. `JRF_HEALTH_URL` é a saúde do ml-jrf, mostrada na Dash.
- **Painel:** `PAINEL_URL` é o endereço público, usado nos links das mensagens do Discord (vazio = sem link).
- **Discord:** `FERIAS_*`, `ETIQUETAS_DISCORD_*` e `BOLETOS_*`. Vazio = sem aviso.
- **Margem:** `MARGEM_LUCRO`, `MARGEM_GORDURA`, `MARGEM_IMPOSTO` e `ML_MAX_RPS` são só os valores iniciais. Depois de salvos pela tela, valem os de `data/ferramentas/config.json`.
- **`AGENDADOR_ATIVO=0`** desliga o aviso dos boletos (para um ambiente de teste).

O `group_add` do serviço `app` no `docker-compose.yml` precisa ser o grupo dono do `/var/run/docker.sock` no host (`getent group docker`). A Dash usa o socket só para ler os logs do `ml-jrf`.

## Deploy

```bash
docker compose up -d --build
```

- O código (tudo em `app/`, inclusive templates, scripts e o `menu.json`) vai dentro da imagem. Depois de mudar, rode `docker compose up -d --build`. Só `data/` é montada.
- `GET /saude` responde 200 com o site e o worker no ar. A homepage do servidor usa esse endereço.

Para testar uma mudança sem trocar a de produção, suba um container temporário com a imagem nova:

```bash
docker compose build
docker compose run --rm -p <porta livre>:8000 app gunicorn -c gunicorn.conf.py 'app.web:create_app()'
```

## Testes

```bash
docker run --rm -u 1000 -e HOME=/tmp -v "$PWD":/src -w /src ml-app:latest \
  sh -c "pip install -q --user -r requirements-dev.txt && python -m pytest"
```

Os testes usam uma pasta de dados temporária e não chamam o ML nem o Discord. Para conferir as telas, use o Playwright em `~/docker/ferramentas/navegador/`, pela porta local do painel.
