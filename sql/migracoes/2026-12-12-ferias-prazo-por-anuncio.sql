-- Férias: o prazo é de cada anúncio (um produto pode ter vários). Guarda, por anúncio, o prazo de antes das
-- férias e o último gravado: {"MLB...": [antes, atual]}.
ALTER TABLE ml_vendas.ferias_produtos
    ADD COLUMN prazos JSON NULL AFTER atual;
