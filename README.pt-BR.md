# Plantonista

[English](README.md) · **Português (Brasil)**

[![Incident drills](https://github.com/GFaria0101/plantonista/actions/workflows/ci.yml/badge.svg)](https://github.com/GFaria0101/plantonista/actions/workflows/ci.yml)

**O site cai às 3 da manhã. Quem levanta para reiniciar? E, se reiniciar não resolver, quem impede o robô de tentar a noite inteira?**

Uma pequena automação de plantão que roda na sua máquina. O Prometheus percebe o incidente, o n8n decide o que fazer e o Ansible executa por SSH. Quando a ação é arriscada, uma pessoa aprova antes. Quando não funciona, a automação para e chama alguém. Tudo roda localmente com Docker. Sem código de empresa, dados de clientes ou serviços pagos.

| Incidente | O que quebra | O que a automação faz |
|---|---|---|
| `site-down` | O nginx para | Reinicia. Um e-mail, depois de resolvido |
| `disk-full` | Os logs enchem o disco | Apaga os logs rotacionados e mais nada |
| `port-taken` | Outro programa ocupa a porta 80, então reiniciar nunca resolve | Tenta duas vezes, para e chama uma pessoa, com o nome do programa |
| `config-drift` | Alguém edita um servidor à mão. O site continua respondendo e nenhum alerta dispara | Encontra a diferença, mostra o diff e pergunta antes de desfazer |
| `stale-approval` | O servidor muda de novo antes de a aprovação chegar | Recusa a aprovação antiga e pergunta outra vez |
| `automation-down` | O próprio n8n para | O Alertmanager chama uma pessoa sem passar pelo n8n. Os alertas pendentes são tratados quando ele volta |

Os e-mails e os workflows estão em inglês.

```mermaid
flowchart LR
  P[Prometheus] --> M[Alertmanager]
  M -- webhook --> N[n8n]
  M -- só se a automação cair --> E[E-mail]
  N -- posso agir? --> D[(PostgreSQL)]
  N -- nome do playbook --> R[Executor do Ansible]
  R -- SSH --> S[web1 e web2]
  P -- verificações --> S
  N -- relato, chamada ou aprovação --> E
```

## Como executar

**Requisitos:** Docker com Compose, Python 3 e cerca de 2 GB de memória livre. A primeira execução baixa as imagens.

```bash
python lab.py up
python lab.py verify
python lab.py down --volumes
```

O `up` gera senhas aleatórias no `.env`, sobe dois servidores Ubuntu vazios, configura os dois com Ansible e carrega os workflows no n8n. O `verify` provoca cada incidente e falha se a reação não for exatamente a esperada: tentativas demais, um e-mail a mais ou a menos, ou uma mudança sem aprovação.

### Passo a passo

1. Abra a caixa de e-mail em <http://127.0.0.1:8025> e o n8n em <http://127.0.0.1:5678>. Entre como `admin@plantonista.lab` com a `N8N_OWNER_PASSWORD` do `.env`.
2. Rode `python lab.py break config-drift`. O site continua respondendo em <http://127.0.0.1:8091>.
3. Em cerca de 30 segundos, um e-mail mostra o diff. Abra o link e aprove ou rejeite.
4. Rode `python lab.py break port-taken` e espere a chamada. Resolva com o [runbook](docs/runbook.md) ou com `python lab.py fix port-taken`.
5. `python lab.py status` mostra cada incidente e o que foi tentado.

![O workflow do n8n que responde aos alertas](docs/workflow-alerts.png)

![O formulário de aprovação com o diff](docs/approval-form.png)

[Runbook](docs/runbook.md) · [Evidências da verificação](docs/verification.md) (em inglês)

## Decisões de projeto

- **Saber a hora de parar.** Cada alerta tem um limite de tentativas por servidor em 10 minutos, somado entre incidentes. Um serviço que volta e cai de novo não é reiniciado para sempre.
- **O limite fica no banco.** O Alertmanager repete alertas e pode entregar o mesmo duas vezes. A decisão é uma função do PostgreSQL com trava de linha, então duas entregas não agem ao mesmo tempo. O n8n mostra o fluxo, e a regra pode ser testada sem ele.
- **O n8n não executa comandos.** Ele não tem a chave SSH. Envia o nome de uma ação e de um servidor a um pequeno executor, que aceita quatro ações e dois servidores.
- **Uma aprovação vale para um diff.** O executor compara o servidor de novo antes de aplicar. Se algo mudou desde o e-mail, ele recusa.
- **O link abre um formulário.** Filtros de e-mail abrem links, então um link que aprovasse direto poderia ser "clicado" por ninguém.
- **Uma espera que sobrevive.** A aprovação fica guardada no PostgreSQL. O `verify` reinicia o n8n entre a pergunta e a resposta.
- **Mudança manual não é alerta.** A auditoria roda o mesmo playbook que configura os servidores, com `--check --diff`. Serviço parado fica de fora, porque o monitoramento já cobre isso.
- **Alguém vigia o vigia.** O alerta sobre o n8n e o executor vai do Alertmanager direto para o e-mail.

## Como alterar um workflow

Edite no n8n, exporte como JSON (**⋯ → Download**), substitua o arquivo em `n8n/workflows` e mantenha o `id`. O `python lab.py up` carrega a versão deste repositório e substitui a que está no n8n.

**Limites do laboratório:** os servidores são containers sem systemd, o n8n usa a conta de administrador do banco e tudo é HTTP simples em `127.0.0.1`. As verificações rodam a cada 5 segundos para o exercício ser curto; em produção, os intervalos normalmente seriam maiores. Se a máquina inteira parar, ninguém é chamado: isso exige uma verificação de fora.

O n8n é gratuito para uso próprio sob a [Sustainable Use License](https://docs.n8n.io/sustainable-use-license/). O código deste repositório está sob a [licença MIT](LICENSE).
