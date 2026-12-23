# FlopChat

Mensageiro de demonstração para celular e computador. Inclui conversas individuais, grupos, perfis fictícios e mensagens que aparecem automaticamente.

## Testar no computador

Com Python instalado, abra a pasta e execute `python app.py`. Abra `http://localhost:8000` no navegador. O arquivo HTML sozinho não conecta as conversas.

## Publicar no Render

Envie os arquivos desta pasta para um repositório do GitHub. Crie um Web Service no Render usando esse repositório, com Python como ambiente.

- Build Command: `pip install -r requirements.txt`
- Start Command: `python app.py`

Para manter as conversas após reinícios na hospedagem, configure a variável `DATABASE_URL` com a conexão do PostgreSQL. Sem ela, o aplicativo usa um arquivo SQLite local, que pode ser perdido na hospedagem.

## Limites da demonstração

Esta versão inclui reações, fotos, áudios de até 14 minutos, conversas fixadas,
busca, indicadores de leitura e status online. A gravação depende da permissão
do microfone e de um navegador compatível em HTTPS ou localhost.
Os avisos são exibidos dentro do aplicativo enquanto ele está aberto.

Os perfis são compartilhados e podem ser escolhidos por qualquer visitante. Não há login privado. Use nomes e mensagens fictícios e evite informações pessoais.
