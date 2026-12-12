"""Use only the project's configured local MCP Resource Claim Helper.

Transport errors after a call are uncertain. They never cause an automatic
retry or a switch to another helper. The operation ledger owns reconciliation.
"""
import asyncio
import json
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .codex import child_environment


REQUIRED = {"claim_status", "claim_acquire", "claim_extend", "claim_extend_deadline", "claim_heartbeat", "claim_release", "claim_reset", "claim_maintain_journal", "claim_report"}


class McpClaims:
    def __init__(self, repository: Path, command: list[str]):
        if not command or not Path(command[0]).is_absolute() or not Path(command[0]).is_file():
            raise ValueError("Configure the existing MCP helper's absolute executable")
        self.repository = repository.resolve()
        self.command = command

    async def _request(self, name: str | None, arguments: dict):
        parameters = StdioServerParameters(command=self.command[0], args=self.command[1:], env=child_environment())
        async with stdio_client(parameters) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=60) as session:
                await session.initialize()
                if name is None:
                    response = await session.list_tools()
                    tools = {tool.name: tool.input_schema for tool in response.tools if tool.name in REQUIRED}
                    if not REQUIRED.issubset(tools):
                        raise ValueError("Configured MCP helper is missing required operations")
                    return {"available": True, "tools": tools, "claim_operations_called": []}
                response = await session.call_tool(name, {"repository": str(self.repository), **arguments})
                payload = response.structured_content
                if payload is None:
                    texts = [part.text for part in response.content if part.type == "text"]
                    if len(texts) != 1:
                        raise ValueError("MCP claim result has no unique structured envelope")
                    payload = json.loads(texts[0])
                if not isinstance(payload, dict) or "exit_code" not in payload:
                    raise ValueError("MCP claim result lacks its exit-code envelope")
                result = payload.get("result", {})
                if result.get("schema_version") != 2 or not isinstance(result.get("outcome"), str):
                    raise ValueError("MCP claim result is not schema version 2")
                return result

    def preflight(self) -> dict:
        """Inspect startup and schemas only; no claim operation is invoked."""
        return asyncio.run(self._request(None, {}))

    def status(self) -> dict:
        return asyncio.run(self._request("claim_status", {}))

    def heartbeat(self, claim_id: str) -> dict:
        return asyncio.run(self._request("claim_heartbeat", {"claim_id": claim_id}))

    def acquire(self, **fields) -> dict:
        return asyncio.run(self._request("claim_acquire", fields))

    def release(self, claim_id: str, disposition: str | None = None) -> dict:
        fields = {"claim_id": claim_id}
        if disposition is not None:
            fields["disposition"] = disposition
        return asyncio.run(self._request("claim_release", fields))

    def reset(self) -> dict:
        return asyncio.run(self._request("claim_reset", {}))
