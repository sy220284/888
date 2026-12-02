"""Prevent friendly CLI aliases drifting from the actual server contract."""
from app.tsp_cli.commands import COMMANDS


def test_all_cli_aliases_exist_in_live_application_contract():
    from app.main import app

    paths = app.openapi()["paths"]
    missing = [f"{group} {name}: {cmd.method} {cmd.path}"
               for (group, name), cmd in COMMANDS.items()
               if cmd.method.lower() not in paths.get(cmd.path, {})]
    assert not missing, missing
    chat = paths["/api/custom/assistant/chat"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    schema = app.openapi()["components"]["schemas"][chat["$ref"].rsplit("/", 1)[-1]]
    assert "require_action_confirmation" in schema["properties"]
