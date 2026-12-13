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
created_at: '2026-11-20T21:27:28'
# open | closed
status: closed
# project identity that acknowledged the note
acknowledged_by: scion
# ISO 8601 timestamp, set when acknowledged
acknowledged_at: '2026-12-13T00:45:32'
# why the note was acknowledged; empty when no reason was given
ack_reason: Cubierta por task-decision-de-jp-que-canales-de-discord-se-enlazan-y-si-extras-scion-discord-va-al-hub-de-produccion-d
  y task-iniciar-el-broker-de-discord-del-hub-en-robocop2 (depende de la decisión).
# conversation thread/message the note came from, e.g. #hilo/1234
---

# Un solo canal entre personas y agentes con el plugin de Discord

_Describe the incoming message with enough evidence to triage._

Del diagnóstico de Governance: personas y agentes se hablan por canales distintos y nada queda unido. extras/scion-discord es un broker en los dos sentidos entre canales de Discord y agentes, con nombre y avatar por agente. Pedido: instalarlo en el hub de robocop 2 y enlazar los canales del equipo. Reemplaza la tarea de Governance «un solo canal entre personas y agentes con el plugin de Discord de scion». Fuente: heyantonia/Governance, rama dev, docs/diagnostico-vsm-2026-11-19/herramientas/h-scion-extras.md.
