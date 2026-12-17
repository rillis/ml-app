-- Aba Full: lote do preço antigo (foto do estoque Full) e avisos de estoque

-- Quando o estoque de cada anúncio Full foi lido pela última vez (base para calcular as entradas)
ALTER TABLE ml_vendas.full_anuncios
    ADD COLUMN lido_em DATETIME NULL AFTER indisponivel_detalhe;

-- Foto do estoque Full: as unidades que estavam no Full na hora da foto são do preço antigo.
-- As vendas pelo Full depois da foto abatem o lote. Quando acaba, o preço do anúncio precisa mudar.
CREATE TABLE IF NOT EXISTS ml_vendas.full_lote_antigo (
    inventory_id VARCHAR(30) PRIMARY KEY,
    foto_em DATETIME NOT NULL,
    qtd INT NOT NULL,
    -- anúncios que vendem deste estoque na hora da foto, com o preço: [{"id", "variacao", "sku", "preco"}]
    anuncios JSON NOT NULL,
    vendidas INT NOT NULL DEFAULT 0,
    conferido_em DATETIME NULL,
    acabou_em DATETIME NULL,
    avisado_em DATETIME NULL,
    preco_mudado_em DATETIME NULL
);

-- Avisos de estoque da aba Full: entrou, zerou e lote antigo acabou (só este vai ao Discord)
CREATE TABLE IF NOT EXISTS ml_vendas.full_avisos (
    id INT AUTO_INCREMENT PRIMARY KEY,
    criado_em DATETIME NOT NULL,
    inventory_id VARCHAR(30) NOT NULL,
    tipo VARCHAR(20) NOT NULL,
    qtd INT NULL,
    anuncio VARCHAR(30) NOT NULL DEFAULT '',
    sku VARCHAR(100) NOT NULL DEFAULT '',
    KEY idx_full_avisos_criado (criado_em)
);
