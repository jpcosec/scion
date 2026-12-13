---
sldb:
  by: agent
  at: '2026-12-13T03:45:32Z'
  authority: generated
  via: save_document_payload
# unclear | suggestion | alert
kind: suggestion
# e.g., other_repo
sender_project: repo-governance
# e.g., target_repo
target_project: scion
# ISO 8601 timestamp
created_at: '2026-11-20T21:27:26'
# open | closed
status: closed
# project identity that acknowledged the note
acknowledged_by: scion
# ISO 8601 timestamp, set when acknowledged
acknowledged_at: '2026-12-13T00:45:32'
# why the note was acknowledged; empty when no reason was given
ack_reason: 'El canal informal es el FanOutBroker del hub: task-iniciar-el-broker-de-telegram-del-hub-en-robocop2
  y task-iniciar-el-broker-de-discord-del-hub-en-robocop2. La lectura del canal por
  el agente de cada desk queda para después de que un broker funcione.'
# conversation thread/message the note came from, e.g. #hilo/1234
---

# Canal informal de mensajes entre repos, personas y agentes

_Describe the incoming message with enough evidence to triage._

Decisión 5 de JP (19-11): un canal informal de mensajes entre repos, personas y agentes, aparte de deskops, aprovechando scion. Decisión del 20-11: el agente interno de cada desk lee ese canal y propone tareas o notas de inbox cuando detecta un compromiso; nada de lo que pasa por el canal compromete por sí solo. scion ya tiene un broker de mensajes con plugins: el canal puede ser un plugin de ese broker, con extras/scion-broker-log como punto de partida, en vez de un servicio nuevo sobre el Postgres. Reemplaza la tarea de Governance «canal informal de mensajes entre repos, personas y agentes sobre scion». Fuente: heyantonia/Governance, rama dev, docs/diagnostico-vsm-2026-11-19/herramientas/h-scion-extras.md.
