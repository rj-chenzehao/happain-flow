from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from langchain_core.runnables import RunnableConfig


def make_lead_agent(config: "RunnableConfig"):
    """Build the graph without making prompt imports load the agent implementation."""
    from .agent import make_lead_agent as build_graph

    return build_graph(config)


__all__ = ["make_lead_agent"]
