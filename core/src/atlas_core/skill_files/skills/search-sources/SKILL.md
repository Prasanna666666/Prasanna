---
name: search-sources
version: 1
tool: POST /v1/fetch
reads: permitted sources only
args: query:text
returns: passages with their source and coverage
---
# Search sources

Use this skill to look for passages that answer the owner's question.

- Send one short query per permitted source.
- Read the coverage: a source that was not searched must be reported as not searched.
- Never search a source the owner did not permit. The Core refuses such a request.
