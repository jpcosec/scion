---
sldb:
  by: agent
  at: '2026-12-10T03:17:58Z'
  authority: generated
  via: create_document
id: task-iniciar-el-broker-de-telegram-del-hub-en-robocop2
status: draft
summary: ''
tags: []
current_node: ritual-execution
history: []
references: []
depends_on: []
pills: []
files: []
pointers: []
task_type: task.code
inherits_from: []
inherit_acceptance_context: false
atoms: []
---

# Iniciar el broker de Telegram del hub en robocop2

## Rationale

_Explain why this task exists or the business driver behind it._

El hub tiene telegram en message_broker.types y el binario scion-plugin-telegram instalado, pero nunca se verificó que los mensajes vayan y vuelvan entre un grupo de Telegram y los agentes.

## Goal

_Describe the concrete result this task must produce._

Hablar con los agentes de scion desde un grupo de Telegram y recibir sus avisos (COMPLETED, WAITING_FOR_INPUT, ERROR).

## Scope

_State what is in scope and what is out of scope._

Bot de @BotFather con Group Privacy apagado; ~/.scion/scion-telegram.yaml (hoy solo 42 bytes) completo con inbound_mode poll, porque el hub no tiene URL HTTPS pública; db_path fuera de /tmp; project_notify_statuses del proyecto SLDB_1; vincular el grupo.

## Implementation Path

_Outline the expected implementation route or affected surface._

extras/scion-telegram/README.md (pasos 1-5); ~/.scion/settings.yaml server.plugins.broker.telegram

## Validation

_List the checks required before this task can close._

- Prueba manual de ida y vuelta con un agente pi en robocop2

## Done When

_Name the observable condition that makes the task complete._

Un mensaje con @-mención en el grupo llega al agente y su respuesta vuelve al grupo; un agente que termina avisa en el grupo.
