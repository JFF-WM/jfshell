from src.core.splash import COMMANDS, parse_command


def test_known_commands_split_into_name_and_argument():
    assert parse_command("step Step 1 of 4 · Preparing\n") == (
        "step",
        "Step 1 of 4 · Preparing",
    )
    assert parse_command("detail Downloading aiohttp") == (
        "detail",
        "Downloading aiohttp",
    )


def test_commands_without_an_argument_are_accepted():
    assert parse_command("ready\n") == ("ready", "")
    assert parse_command("quit") == ("quit", "")
    assert parse_command("detail\n") == ("detail", "")


def test_command_names_are_case_insensitive():
    assert parse_command("STEP hello") == ("step", "hello")


def test_blank_and_unknown_lines_are_ignored():
    assert parse_command("") == ("", "")
    assert parse_command("\n") == ("", "")
    assert parse_command("explode now") == ("", "")


def test_run_py_only_sends_commands_the_splash_understands():
    assert COMMANDS == {"step", "detail", "ready", "quit"}
