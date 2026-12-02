"""Milestone 3 demo: three specialist agents, each connected only to its own MCP server.

    python demo_m3.py --list                          no API key needed
    python demo_m3.py accounts "your question"        ask one specialist (uses the API)
    python demo_m3.py transactions "your question"
    python demo_m3.py service "your question"

Try these:
    python demo_m3.py accounts "What is the balance of ACC1001?"
    python demo_m3.py transactions "Give me the November 2026 statement for ACC1001"
    python demo_m3.py service "Order a 25 leaf chequebook for ACC1001"

And a wrong-door test: ask a specialist about something that is not its area.
    python demo_m3.py accounts "Order a 25 leaf chequebook for ACC1001"
The accounts agent has no chequebook tool, so it should say that this is outside its area.
Compare the tokens_in figure with demo_m2.py: each specialist sends fewer tool descriptions.

You still pick the specialist yourself. In Milestone 4 a coordinator agent will do that.
All data is fake, and there is still no authorisation.
"""

import json
import sys

from dotenv import load_dotenv

from bank_agents.errors import AgentError, ModelCallError
from bank_agents.logging_setup import configure_logging
from bank_agents.specialists import SPECIALISTS, SpecialistTeam

load_dotenv()
configure_logging()


def list_team() -> None:
    with SpecialistTeam() as team:
        for name in team.names:
            spec = SPECIALISTS[name]
            tools = team.tools_for(name)
            size = len(json.dumps([t.to_api() for t in tools]))
            print(f"\n[{spec.name}]  connected to the {name} server only")
            print(f"  handles: {spec.description}")
            print(f"  tools ({len(tools)}, about {size} characters of descriptions):")
            for tool in tools:
                print(f"    {tool.name}")


def ask(name: str, question: str) -> None:
    with SpecialistTeam(name) as team:  # starts only the one server it needs
        agent = team.agent(name)
        try:
            result = agent.run(question)
        except ModelCallError as e:
            sys.exit(
                f"The model call failed ({e}). Check that ANTHROPIC_API_KEY is set in "
                ".env and that your Console account has credits."
            )
        except AgentError as e:
            sys.exit(f"The agent stopped before finishing: {type(e).__name__}: {e}")
    print()
    print(result.answer)
    print(
        f"\n[run {result.run_id} by {agent.name}: {result.steps} steps, "
        f"tools {result.tools_called}, tokens {result.input_tokens} in / "
        f"{result.output_tokens} out]"
    )


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["--list"]:
        list_team()
    elif len(args) >= 2 and args[0] in SPECIALISTS:
        ask(args[0], " ".join(args[1:]))
    else:
        print(__doc__)
