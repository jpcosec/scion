---
sldb:
  by: agent
  at: '2026-12-13T03:45:47Z'
  authority: generated
  via: create_document
id: task-el-hook-pre-start-deskops-sirve-para-desks-fuera-de-sldb-1-sin-montar-sldb-1-en-escritura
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

# El hook pre-start-deskops sirve para desks fuera de SLDB_1 sin montar SLDB_1 en escritura

## Rationale

_Explain why this task exists or the business driver behind it._

hooks/pre-start-deskops.sh exige que el workspace sea la raíz de SLDB_1 y hace uv tool install --editable de sldb y deskops; un agente de otro desk (primero heyantonia/shared_llm-gateway, pedido de Governance) necesitaría escritura sobre SLDB_1. Nota de inbox 20261123-014315.

## Goal

_Describe the concrete result this task must produce._

Un agente de un desk ajeno arranca con sldb y deskops instalados sin acceso de escritura a SLDB_1.

## Scope

_State what is in scope and what is out of scope._

IN: modo no editable del hook (instalar sldb y deskops desde git o wheel fijados por versión) elegido por variable o por plantilla; mantener el modo editable para SLDB_1. OUT: despachar agentes de Governance.

## Implementation Path

_Outline the expected implementation route or affected surface._

hooks/pre-start-deskops.sh; plantillas de deskops del fork

## Validation

_List the checks required before this task can close._

- Prueba del hook en un contenedor con un workspace que no es SLDB_1

## Done When

_Name the observable condition that makes the task complete._

Un agente cuyo workspace no es SLDB_1 tiene deskops y sldb en el PATH y el modo editable de SLDB_1 sigue funcionando.
