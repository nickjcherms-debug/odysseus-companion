"""Start the built connector program and list its tools over MCP (stdio).

Usage: python check_built_program.py <path-to-odysseus-github-mcp.exe> [args...]
"""
import asyncio
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main(exe: str, args: list):
    params = StdioServerParameters(command=exe, args=args, env={
        **os.environ, "GITHUB_TOKEN": "smoke-test", "ODIE_GITHUB_REPOS": "me/*"})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = sorted(t.name for t in (await session.list_tools()).tools)
            print(tools)
            assert "github_push_branch" in tools and len(tools) == 11, tools
            # A blocked repo is refused by the policy, without contacting GitHub.
            r = await session.call_tool("github_read", {"repo": "stranger/repo"})
            text = r.content[0].text
            print(text)
            assert "allow list" in text


asyncio.run(main(sys.argv[1], sys.argv[2:]))
