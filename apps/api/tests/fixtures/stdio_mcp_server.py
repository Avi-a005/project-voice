"""A minimal MCP server over stdio, started by tests as an operator-allowed server."""

from mcp.server.fastmcp import FastMCP

server = FastMCP("stdio-test")


@server.tool()
def multiply(a: int, b: int) -> int:
    """Multiply two numbers."""
    return a * b


if __name__ == "__main__":
    server.run("stdio")
