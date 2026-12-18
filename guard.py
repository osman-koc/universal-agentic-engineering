"""Optional Claude Code PreToolUse policy for read-only subagents."""
import json
import sys


def allowed(event):
    if not isinstance(event, dict) or event.get("hook_event_name") != "PreToolUse":
        return False
    if not isinstance(event.get("tool_name"), str) or not event["tool_name"]:
        return False
    if "agent_id" not in event and "agent_type" not in event:
        return True
    return event["tool_name"] in {"Read", "Grep", "Glob"}


if __name__ == "__main__":
    try:
        if allowed(json.load(sys.stdin)):
            sys.exit(0)
    except ValueError:
        pass
    print("Subagent tool denied or invalid event", file=sys.stderr)
    sys.exit(2)
