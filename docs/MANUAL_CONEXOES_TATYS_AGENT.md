# Manual de Conexões — Taty's Agent (Taty's English Class)

Este guia explica passo a passo como a **Professora Tatiana** conecta cada ferramenta ao **Taty's Agent** diretamente pelo painel (`Dashboard → Taty's Agent → Conexões`).

---

## 1. Google Calendar (Agenda de Aulas — Somente Leitura)
**Para que serve:** permite ao agente enxergar suas próximas aulas e montar a **Cola de 1 Minuto (Briefing Pré-aula)** com um clique antes de cada aluno entrar.

**Como conectar:**
1. Acesse [calendar.google.com](https://calendar.google.com) pelo computador.
2. No menu lateral esquerdo, passe o mouse na agenda onde ficam suas aulas, clique nos **3 pontinhos** → **Configurações e compartilhamento**.
3. Role até a seção **Integrar agenda** e copie o link em **Endereço secreto no formato iCal** (termina com `.ics`).
4. No painel do sistema, vá em **Dashboard → Taty's Agent → Conexões → Google Calendar → Configurar Calendar**.
5. Cole o link `.ics`, clique em **Testar agenda (.ics)** e depois em **Salvar e sincronizar**.
6. **Dica:** coloque o nome do aluno no título da aula (ex.: `Aula Maria - B1` ou `Caio Conversation`) para o sistema vincular o aluno automaticamente.

> **Segurança:** o link é salvo criptografado e usado **apenas para leitura**. O agente nunca edita nem apaga compromissos.

---

## 2. Notion (Planos de Aula, Wikis e Notas)
**Para que serve:** o agente lê suas páginas autorizadas (e subpáginas automáticas) para montar trilhas, flashcards, briefings e sugestões alinhadas ao seu método.

**Como conectar:**
1. Acesse [notion.so/my-integrations](https://www.notion.so/my-integrations) e crie uma integração interna (ex.: `Taty's Agent`).
2. Copie o **Internal Integration Secret** (`ntn_...` ou `secret_...`).
3. No Notion, abra sua página principal de aulas/materiais, clique em `...` (canto superior direito) → **Conectar a** → selecione a integração criada.
4. No sistema, vá em **Dashboard → Taty's Agent → Conhecimento**, cole a chave, clique em **Testar e listar páginas**, marque as páginas desejadas e clique em **Salvar e sincronizar**.

> **Segurança:** o agente só acessa as páginas que você autorizar explicitamente.

---

## 3. Google Drive (Apostilas & PDFs via RAG)
**Para que serve:** suas apostilas e PDFs do Google Drive alimentam o agente na hora de co-criar trilhas, preparar briefings pré-aula e gerar flashcards.

**Como usar:**
1. Mantenha seus materiais pedagógicos na pasta compartilhada de aulas no Google Drive (pastas chamadas `PESSOAIS` são ignoradas automaticamente).
2. Na aba **Conexões**, mantenha marcada a opção **Usar no agente** no card **Google Drive**.
3. Sempre que subir novos PDFs importantes, clique em **Sincronizar Drive** no próprio card (a tela avançada de gestão do RAG fica restrita ao programador).

---

## 4. E-mail & Notificações no App
**Para que serve:** o agente envia mensagens de incentivo e resumos pós-aula no seu estilo por e-mail oficial da Taty's English Class e/ou notificação dentro do app.

**Como personalizar:**
1. Não exige nova senha ou API: o envio já está conectado ao servidor oficial do sistema.
2. Para ajustar o estilo de escrita, edite o **Tom de voz** em **Objetivo e Tom** ou o prompt **Comunicação com Alunos (E-mail e App)** na aba **Prompts**.
3. Nos fluxos de **Pós-aula em 30s** e **Inbox de Aprovações**, as mensagens ficam em rascunho até você clicar em **Aprovar e Aplicar**.

> **Privacidade:** respeita automaticamente alunos que desativaram notificações por e-mail no perfil.

---

## 5. Telegram (Bot Privado no Celular — Em Preparo / Aguardando Liberação)
**Para que serve:** quando você decidir liberar, permitirá enviar mensagens de texto ou **áudio (nota de voz)** pelo celular fora de casa para o agente executar tarefas em segundo plano.

**Status atual:** estrutura 100% preparada, porém **bloqueada por padrão** até alinharmos se você prefere ativá-lo.

**Como configurar quando decidir liberar:**
1. No Telegram, abra conversa com **@BotFather**, envie `/newbot` e crie seu bot privado (ex.: `Taty Agent Bot`).
2. Copie o **Bot Token** gerado pelo `@BotFather`.
3. Envie `/start` para o **@userinfobot** no Telegram para descobrir seu **ID numérico** (usado para travar o bot exclusivamente para você).
4. Peça ao Caio para ativar o botão **Liberar Telegram** em **Conexões**, cole o Bot Token + seu Chat ID, escolha **Dashboard + Telegram** e clique em **Salvar e sincronizar**.

---

## 6. WhatsApp (WAHA / Possível Migração para Evolution API)
**Status atual:** mantido exclusivamente para as notificações já configuradas no sistema (**WhatsApp Config**). O agente **não** conversa automaticamente com alunos pelo WhatsApp sem sua autorização expressa.
