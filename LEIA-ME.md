# FlopBank funcional de demonstração

O site cadastra perfis fictícios com CDP no formato 000.000.000-00, permite Pox e mostra saldo, extrato e cartão de demonstração. O painel consulta as atualizações a cada 3 segundos.

## Teste local

Com Python 3 instalado, abra esta pasta no terminal e execute `python app.py`. Acesse http://localhost:8000. Crie dois perfis com CDPs fictícios diferentes. Os dados locais ficam em flopbank.db.

## Hospedagem no Render

1. Envie os arquivos desta pasta para a raiz de um repositório GitHub.
2. Crie um Web Service no Render com linguagem Python, Build Command `pip install -r requirements.txt` e Start Command `python app.py`.
3. Configure DATABASE_URL com o endereço de conexão do PostgreSQL hospedado. Sem ele o serviço hospedado não inicia, para evitar perder dados ao reiniciar.
4. Escolha o plano desejado e publique. Compartilhe o endereço onrender.com com os participantes do teste.

Confira preços e validade do PostgreSQL antes de criar o serviço. O plano gratuito do PostgreSQL do Render expira após 30 dias.

## Limitações

Esta é uma demonstração compartilhada, sem autenticação privada. Qualquer pessoa com um CDP cadastrado pode abrir o perfil de teste. Use somente dados fictícios. Não há integração com dinheiro real nem emissão de cartões reais. A conexão PostgreSQL hospedada precisa ser testada no serviço escolhido.
