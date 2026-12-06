"""MCP server: exposes the copilot as tools that any MCP client (Claude Desktop, IDE agents, other LangGraph
agents) can call over Streamable HTTP at /mcp/ . Protected by a bearer token (MCP_TOKEN)."""
import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse

from . import jira
from .agent import ask
from .config import get_settings
from .retrieval import search

mcp = MCPServer(
    name="nexaops-loan-policy",
    instructions="Search RBI and bank lending policy documents, ask cited questions, and raise Jira tickets.",
)


@mcp.tool()
async def search_policies(query: str, top_k: int = 5) -> list[dict]:
    """Hybrid (keyword + vector) search over the loaded lending policy documents. Returns passages with title and page."""
    hits, _ = await anyio.to_thread.run_sync(search, query, "hybrid", max(1, min(top_k, 10)))
    return [h.as_dict() for h in hits]


@mcp.tool()
async def ask_policy_copilot(question: str) -> dict:
    """Ask the loan policy copilot. Answers only from the documents, with [n] citations, or refuses."""
    result = await anyio.to_thread.run_sync(lambda: ask(question, username="mcp", allow_tools=False))
    return {
        "answer": result["answer"],
        "refused": result["refused"],
        "sources": [{"n": s["n"], "title": s["title"], "page": s["page"]} for s in result["sources"] if s["cited"]],
    }


@mcp.tool()
async def create_jira_ticket(summary: str, description: str) -> dict:
    """Create a Jira ticket for the policy/compliance team."""
    return await anyio.to_thread.run_sync(jira.create_issue, summary, description)


def build_mcp_app():
    inner = mcp.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            token = get_settings().mcp_token
            headers = dict(scope.get("headers") or [])
            given = headers.get(b"authorization", b"").decode()
            if not token or given != f"Bearer {token}":
                await JSONResponse({"error": "MCP disabled or bad token"}, status_code=401)(scope, receive, send)
                return
        await inner(scope, receive, send)

    return guarded
