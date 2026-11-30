-- Férias por conta: cada conta do ML (token do ml-tokens) tem as suas férias, independentes das outras.
-- As férias que já existiam são da conta padrão do ml-app (ML_TOKEN_NOME): troque o nome abaixo se for outro.
ALTER TABLE ml_vendas.ferias
    ADD COLUMN conta VARCHAR(40) NOT NULL DEFAULT '' AFTER id,
    ADD KEY conta_status (conta, status);
UPDATE ml_vendas.ferias SET conta = 'jrf-dev' WHERE conta = '';
