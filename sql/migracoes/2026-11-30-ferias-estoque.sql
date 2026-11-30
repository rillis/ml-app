-- Férias com estoque: Full e Flex têm o estoque local zerado no início; na volta todos os produtos recebem o
-- estoque da volta da conta (ferias_contas.estoque_volta) no estoque local.
CREATE TABLE IF NOT EXISTS ml_vendas.ferias_contas (
    conta VARCHAR(40) PRIMARY KEY,              -- nome do token no ml-tokens
    estoque_volta SMALLINT UNSIGNED NOT NULL,   -- estoque local que todos os produtos recebem na volta
    atualizado_em DATETIME NOT NULL
);

ALTER TABLE ml_vendas.ferias_produtos
    ADD COLUMN tipo ENUM('prazo', 'zerar', 'repor') NOT NULL DEFAULT 'prazo' AFTER user_product,
    ADD COLUMN estoque_original INT NULL AFTER atual, -- estoque local antes das férias (Full e Flex)
    ADD COLUMN estoque_atual INT NULL AFTER estoque_original,
    ADD COLUMN reposto_em DATETIME NULL AFTER estoque_atual;

ALTER TABLE ml_vendas.ferias_rodadas
    ADD COLUMN zerados INT NOT NULL DEFAULT 0 AFTER pulados,
    ADD COLUMN repostos INT NOT NULL DEFAULT 0 AFTER zerados;
