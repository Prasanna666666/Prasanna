---
name: read-passage
version: 1
tool: GET /v1/tasks/{task_id}/citations/{index}
reads: one cited passage of a finished task
args: task_id:id, index:integer
returns: the exact passage text
---
# Read passage

Use this skill to read the exact text of a cited passage before quoting it.

- Quote the text exactly. Do not reword figures or dates.
- Only passages of the current task can be read.
