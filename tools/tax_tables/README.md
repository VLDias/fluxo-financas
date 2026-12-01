# Extrator das tabelas de INSS e IRRF

Mantém `app/src/main/assets/tax_tables.json`, uma tabela por ano. O app é offline:
ele lê esse JSON embarcado e usa a tabela do ano do mês calculado. Se ainda não
houver tabela para o ano, usa a mais recente anterior e mostra um aviso na aba
Salário.

## Uso

Somente Python 3.10+ (biblioteca padrão):

```bash
python3 tools/tax_tables/update_tables.py
python3 tools/tax_tables/update_tables.py --check   # sai 2 se houver mudança
```

O script:

1. descobre o ano mais recente publicado na página de tabelas da Receita;
2. baixa a página do INSS e a da Receita;
3. extrai a tabela progressiva do INSS, a tabela mensal do IRRF, a dedução por
   dependente, o limite do desconto simplificado e os parâmetros da redução;
4. valida faixas, alíquotas e parâmetros;
5. mescla a tabela no JSON, preservando os anos anteriores.

Se o layout das páginas mudar, ele falha com uma mensagem explícita em vez de
gravar valores duvidosos. Nesse caso, ajuste o parser e rode de novo.

## GitHub Action

`.github/workflows/tax-tables.yml` roda no dia 5 de cada mês e também pode ser
disparada manualmente. Quando o JSON muda, abre um PR com o diff para revisão.
Depois do merge, é preciso gerar um release do app para a tabela nova chegar aos
aparelhos — o app não baixa tabelas em tempo de execução.
