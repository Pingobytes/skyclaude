import asyncio
import json
import sys

import pytest

from skyclaude.providers.base import Message, ProviderError
from skyclaude.providers.claude_code import ClaudeCodeProvider, child_env, command
from skyclaude.types import Frame

FAKE = """#!{python}
import json, sys
init, result = {init!r}, {result!r}
print(json.dumps(init), flush=True)
msg = json.loads(sys.stdin.readline())
kinds = [b["type"] for b in msg["message"]["content"]]
if not result["is_error"]:
    for t in ("click 1 2\\n", " ".join(kinds)):
        print(json.dumps({{"type": "stream_event", "event": {{"type": "content_block_delta", "delta": {{"type": "text_delta", "text": t}}}}}}), flush=True)
print(json.dumps(result), flush=True)
"""


def fake_claude(tmp_path, source="none", error=None):
    p = tmp_path / ("claude.py" if sys.platform == "win32" else "claude")
    p.write_text(FAKE.format(
        python=sys.executable,
        init={"type": "system", "subtype": "init", "apiKeySource": source},
        result={"type": "result", "is_error": bool(error), "result": error or "", "usage": {"output_tokens": 3}}))
    p.chmod(0o755)
    if sys.platform == "win32":
        p = tmp_path / "claude.cmd"
        p.write_text(f'@"{sys.executable}" "%~dp0claude.py"')
    return ClaudeCodeProvider("sonnet", str(p))


def ask(provider, times=1):
    async def go():
        out = []
        for _ in range(times):
            msgs = [Message("system", "S"), Message("user", "U")]
            out.append("".join([c async for c in provider.stream(msgs, images=[Frame(b"x", 1, 1, 0.0)])]))
        spare = bool(provider._pool or provider._warming)
        await provider.aclose()
        assert spare and not provider._pool and not provider._warming
        return out
    return asyncio.run(go())


def test_streams_text_and_images(tmp_path):
    p = fake_claude(tmp_path)
    assert ask(p, 3) == ["click 1 2\nimage text"] * 3
    assert p.timing.output_tokens == 3 and p.timing.first_token_at


def test_plan_limit_and_api_key_are_errors(tmp_path):
    with pytest.raises(ProviderError, match="usage limit"):
        ask(fake_claude(tmp_path, error="usage limit reached"))
    with pytest.raises(ProviderError, match="not your plan"):
        ask(fake_claude(tmp_path, source="ANTHROPIC_API_KEY"))


def test_child_has_no_keys_and_no_tools():
    env = child_env({"ANTHROPIC_API_KEY": "k", "CLAUDECODE": "1", "CLAUDE_CONFIG_DIR": "/c", "PATH": "/bin"})
    assert env == {"CLAUDE_CONFIG_DIR": "/c", "PATH": "/bin"}
    cmd = command("claude", "sonnet", "S")
    assert cmd[cmd.index("--tools") + 1] == "" and "--strict-mcp-config" in cmd and "--safe-mode" in cmd
    assert "--dangerously-skip-permissions" not in cmd
    json.dumps(cmd)
