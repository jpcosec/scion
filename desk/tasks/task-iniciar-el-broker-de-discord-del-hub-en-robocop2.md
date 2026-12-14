---
sldb:
  by: agent
  at: '2026-12-14T06:09:24Z'
  authority: generated
  via: save_document_payload
id: task-iniciar-el-broker-de-discord-del-hub-en-robocop2
status: draft
summary: '2026-12-14: JP decidió Discord en el hub de robocop2 junto a Telegram. Binario
  compilado desde extras/scion-discord (main d2285fb1c) e instalado en ~/.local/bin/scion-plugin-discord,
  junto a scion-plugin-telegram. Falta: credenciales del bot (bot_token, application_id,
  public_key, guild_ids opcional) y canales; luego entrada plugins.broker.discord
  en settings.yaml y discord en server.message_broker.types.'
tags: []
current_node: ritual-execution
history: []
references: []
depends_on:
- task-iniciar-el-broker-de-telegram-del-hub-en-robocop2
- task-decision-de-jp-que-canales-de-discord-se-enlazan-y-si-extras-scion-discord-va-al-hub-de-produccion-d
pills: []
files: []
pointers: []
task_type: task.code
inherits_from: []
inherit_acceptance_context: false
atoms: []
---

# Iniciar el broker de Discord del hub en robocop2

## Rationale

_Explain why this task exists or the business driver behind it._

scion-discord trae mensajería bidireccional con identidad por agente (nombre y avatar vía webhooks) y no necesita URL pública: la entrada llega por el Gateway, una conexión saliente.

## Goal

_Describe the concrete result this task must produce._

Tener los agentes de scion en un servidor de Discord, un hilo por conversación, junto a Telegram en el FanOutBroker.

## Scope

_State what is in scope and what is out of scope._

Crear la aplicación y el bot en discord.com/developers con los intents Message Content y Server Members; invitarlo con los permisos del README (incluye Manage Webhooks); compilar scion-plugin-discord en ~/.local/bin; agregar discord a server.message_broker.types y server.plugins.broker.discord con bot_token, application_id, public_key y guild_ids; reiniciar el hub.

## Implementation Path

_Outline the expected implementation route or affected surface._

extras/scion-discord/README.md; ~/.scion/settings.yaml

## Validation

_List the checks required before this task can close._

- Prueba manual de ida y vuelta en Discord y en Telegram tras el reinicio del hub

## Done When

_Name the observable condition that makes the task complete._

/scion responde en el servidor, un mensaje con @-mención llega al agente y su respuesta aparece con el nombre del agente; Telegram sigue funcionando.
