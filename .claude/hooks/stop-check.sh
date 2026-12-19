#!/usr/bin/env bash
# Stop hook: keep the agent working until its changes are committed and pushed.
# Escape hatch: create .claude/allow-stop (local, not committed) to let a stop through.
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
[ -f .claude/allow-stop ] && exit 0
dirty=$(git status --porcelain -- . ':!.claude' 2>/dev/null | grep -c .)
ahead=$(git rev-list --count '@{u}..HEAD' 2>/dev/null || echo 0)
if [ "${dirty:-0}" -gt 0 ] || [ "${ahead:-0}" -gt 0 ]; then
  printf '{"decision":"block","reason":"Not finished: %s uncommitted path(s) and %s unpushed commit(s). Commit and push, then continue the remaining work. To allow a stop, create .claude/allow-stop."}\n' "$dirty" "$ahead"
fi
exit 0
