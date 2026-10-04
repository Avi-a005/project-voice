from app.workflows.insights import Insights, add_trace


def test_traces_are_added_up() -> None:
    insights = Insights()
    add_trace(
        insights,
        {
            "node_id": "end",
            "ended": True,
            "trace": [
                {"event": "enter", "node_id": "start"},
                {"event": "exit", "node_id": "start", "edge_id": "e1"},
                {"event": "enter", "node_id": "ask"},
                {"event": "tool", "node_id": "ask", "status": "timeout"},
                {"event": "enter", "node_id": "ask"},
                {"event": "exit", "node_id": "ask", "edge_id": "e2"},
                {"event": "enter", "node_id": "end"},
            ],
        },
    )
    add_trace(
        insights,
        {
            "node_id": "ask",
            "ended": False,
            "trace": [
                {"event": "enter", "node_id": "start"},
                {"event": "exit", "node_id": "start", "edge_id": "e1"},
                {"event": "enter", "node_id": "ask"},
                {"event": "error", "node_id": "ask", "message": "missing node x"},
            ],
        },
    )
    assert (insights.conversations, insights.ended) == (2, 1)
    ask = insights.nodes["ask"]
    assert (ask.reached, ask.entries, ask.stopped_here, ask.errors, ask.tool_failures) == (
        2,
        3,
        1,
        1,
        1,
    )
    assert insights.nodes["end"].ended_here == 1
    assert insights.edges == {"e1": 2, "e2": 1}
    assert insights.errors == {"missing node x": 1}
