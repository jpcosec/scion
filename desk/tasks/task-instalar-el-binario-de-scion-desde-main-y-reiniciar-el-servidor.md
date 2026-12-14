---
sldb:
  by: agent
  at: '2026-12-14T03:44:41Z'
  authority: generated
  via: save_document_payload
id: task-instalar-el-binario-de-scion-desde-main-y-reiniciar-el-servidor
status: draft
summary: '2026-12-14: binario 61a41213 instalado; servidor arriba con imágenes ghcr.io/jpcosec:6bb122ff
  (image_registry cambiado, settings.yaml.bak-20261214); hook deskops-tools actualizado
  en el hub. Agente pi smoke-1214: start ok (deskops y sldb 0.1.16 vía hook), stop
  + resume ok (ya no falla #1350). Falta: reincarnate con handoff. El hook no vuelve
  a correr tras resume: tarea aparte (task-tras-resume-el-hook-del-proyecto-...).'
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

# Instalar el binario de scion desde main y reiniciar el servidor

## Rationale

_Explain why this task exists or the business driver behind it._

El binario instalado en robocop2 es 1318fb84 (2026-11-28), anterior al merge de upstream (42efce67b) y a los Agent Plugins de pi (7b6a39cdc). Los arreglos de #1350 (resume/wake/reincarnate) y del hook en cada arranque solo existen en main.

## Goal

_Describe the concrete result this task must produce._

El servidor de robocop2 corre el binario de main, con git 2.56 en el PATH, y resume, wake y reincarnate funcionan.

## Scope

_State what is in scope and what is out of scope._

IN: compilar ./cmd/scion desde main (make web antes, la web va embebida), instalar en ~/.local/bin guardando el binario anterior, reiniciar scion server con ~/.local/bin primero en el PATH en una ventana sin agentes vivos. OUT: imágenes (otra tarea).

## Implementation Path

_Outline the expected implementation route or affected surface._

FORK.md sección Pendiente; ~/.local/bin/scion; proceso scion server start --foreground

## Validation

_List the checks required before this task can close._

- Prueba en vivo de start/stop/resume/reincarnate con un agente pi de prueba en robocop2

## Done When

_Name the observable condition that makes the task complete._

scion version muestra el commit de main; start, stop y resume de un agente conservan el id; reincarnate con handoff llega a generation 2; el hook 30-project-custom corre tras resume.
