"""Project explicitly public speech out of old tagged QQ messages."""

import html
import json
import re


_NAMES = (r"monologue|speech|decision|tool_call|tool_result|tool_response|cmd|action|pulse|"
          r"think|analysis|reasoning|scratchpad|task_progress|previous_pass")
_MARKER = re.compile(rf"<\s*(/?)\s*({_NAMES})(?=\s|/|>|$)", re.I)
_TAG = re.compile(rf"<\s*(/?)\s*({_NAMES})(?=\s|/|>|$)([^<>]*)>", re.I)


def public_qq_reply(text: str) -> str:
    """Plain final text is accepted; tagged input needs one closed public block."""
    if not isinstance(text, str):
        return ""
    decoded = html.unescape(text)
    if not _MARKER.search(decoded):
        return text.strip()

    stack = []
    public = None
    finalized = False
    for marker in _MARKER.finditer(decoded):
        tag = _TAG.match(decoded, marker.start())
        if not tag:
            return ""
        close, name, attrs = tag.groups()
        name = name.casefold()
        if stack and stack[-1][0] == "speech" and not (close and name == "speech"):
            return ""  # no private blocks or commands inside public speech
        if close:
            if attrs.strip() or not stack or stack[-1][0] != name:
                return ""
            _, start = stack.pop()
            if not stack:
                body = decoded[start:tag.start()].strip()
                if name == "speech":
                    if public is not None:
                        return ""
                    public = body
                elif name == "decision":
                    if finalized:
                        return ""
                    try:
                        decision = json.loads(body)
                    except ValueError:
                        return ""
                    if not isinstance(decision, dict) or decision.get("phase") != "final" or decision.get("tool_request"):
                        return ""
                    finalized = True
                elif name in ("tool_call", "cmd", "action"):
                    return ""  # a tool request cannot be a final reply
        elif name != "pulse" and not attrs.rstrip().endswith("/"):
            stack.append((name, tag.end()))
    return (public or "") if finalized and not stack else ""
