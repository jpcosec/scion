---
subject: model <= TaskDoc
where: current_node = "ritual-closeout"
condition: 'has(task_type) or nonempty(closeout_evidence) or (any(^subject: kind = "evidence" and fact = "tests" and anchor_state = "intact" and verdict = "accepted") and any(^subject: kind = "evidence" and fact = "commit" and anchor_state = "intact" and verdict = "accepted") and (any(^subject: kind = "evidence" and fact = "atom" and anchor_state = "intact" and verdict = "accepted") or any(^subject: kind = "evidence" and fact = "materialization" and anchor_state = "intact" and verdict = "accepted")))'
severity: error
moment: on_transition
message: Una tarea sin task_type ni closeout_evidence declarada se cierra como
  task.code, con recibos evidence aceptados e intactos de tests, commit y atom
  o materialization (los escribe deskops closeout verify).
---

# Cierre de código implícito
