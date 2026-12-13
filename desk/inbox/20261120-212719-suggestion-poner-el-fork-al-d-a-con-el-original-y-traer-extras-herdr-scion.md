---
sldb:
  by: agent
  at: '2026-12-13T03:45:30Z'
  authority: generated
  via: save_document_payload
# unclear | suggestion | alert
kind: suggestion
# e.g., other_repo
sender_project: repo-governance
# e.g., target_repo
target_project: scion
# ISO 8601 timestamp
created_at: '2026-11-20T21:27:19'
# open | closed
status: closed
# project identity that acknowledged the note
acknowledged_by: scion
# ISO 8601 timestamp, set when acknowledged
acknowledged_at: '2026-12-13T00:45:28'
# why the note was acknowledged; empty when no reason was given
ack_reason: 'Hecho el 2026-12-09/10: merge de upstream entero en 42efce67b (decisión
  de JP: opción A); extras/herdr-scion enlazado en el herdr 0.9.5 de robocop2. Ver
  FORK.md.'
# conversation thread/message the note came from, e.g. #hilo/1234
---

# Poner el fork al día con el original y traer extras/herdr-scion

_Describe the incoming message with enough evidence to triage._

El fork está 795 commits atrás de GoogleCloudPlatform/scion y 47 adelante. El original trae desde el 2026-11-09 extras/herdr-scion: un plugin de herdr que muestra los agentes de scion como paneles con su estado (descubrimiento al partir, puente de estado cada 4 s, adjuntarse, partir un agente desde una plantilla, tablero en mosaico, etiqueta scion:<proyecto>/<agente> por panel). JP (20-11) pidió revisar los extras, en particular este. Pedido: fusionar el original, o al menos traer extras/herdr-scion, enlazarlo con herdr plugin link y probarlo contra el hub de robocop 2. El tablero pide herdr 0.9.1; el laptop de JP tiene 0.9.0. Fuente: heyantonia/Governance, rama dev, docs/diagnostico-vsm-2026-11-19/herramientas/h-scion-extras.md.
