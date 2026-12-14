---
sldb:
  by: agent
  at: '2026-12-14T03:44:22Z'
  authority: generated
  via: create_document
id: task-tras-resume-el-hook-del-proyecto-no-se-re-instala-y-el-harness-pierde-deskops-y-sldb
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

# Tras resume, el hook del proyecto no se re-instala y el harness pierde deskops y sldb

## Rationale

_Explain why this task exists or the business driver behind it._

Probado el 2026-12-14 con el binario 61a41213 e imágenes ghcr.io/jpcosec 6bb122ff (agente pi smoke-1214 en sldb-1): el primer start corre el hook 30-project-custom (deskops y sldb 0.1.16 instalados); tras stop + resume, pre-start.d solo tiene 20-harness-provision, /usr/local/bin ya no tiene los enlaces y el PATH del harness no incluye ~/.local/bin, así que pi no encuentra deskops ni sldb. pkg/agent/run.go:1501 re-escribe el hook con opts.ProjectPreStartHookScript, pero el camino de resume no lo trae (solo se fija en create: pkg/runtimebroker/start_context.go:1214 desde in.Config; pkg/hub/httpdispatcher.go:1200), así que lo borra.

## Goal

_Describe the concrete result this task must produce._

Tras stop + resume (y wake, reincarnate) el hook del proyecto vuelve a correr y el harness encuentra deskops y sldb.

## Scope

_State what is in scope and what is out of scope._

IN: que el broker o el hub entreguen ProjectPreStartHookScript también en resume/restart (mirar si upstream ya lo corrigió antes de parchear), test Go del camino de resume. OUT: el contenido del hook.

## Implementation Path

_Outline the expected implementation route or affected surface._

pkg/hub/httpdispatcher.go (DispatchAgentRestart/start de agente existente); pkg/runtimebroker/start_context.go; pkg/agent/run.go:1491-1507

## Validation

_List the checks required before this task can close._

- Prueba en vivo: start, stop, resume de un agente pi en sldb-1 y deskops --version desde el harness

## Done When

_Name the observable condition that makes the task complete._

Un agente pi en sldb-1 tras stop + resume tiene 30-project-custom en pre-start.d y deskops en el PATH del harness.
