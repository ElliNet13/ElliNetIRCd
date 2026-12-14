from __future__ import annotations

import pytest

from ellinetircd.config import Config, ConfigError
from ellinetircd.protocol.message import Message, ParseError, parse, truncate_utf8
from ellinetircd.protocol.text import fold, mask_matches, normalize_mask, redact_secrets, valid_channel, valid_nick
from ellinetircd.ratelimit import FailureLimiter, TokenBucket


def test_parse_simple() -> None:
    message = parse(":nick!u@h PRIVMSG #chan :hello  world")
    assert message.source == "nick!u@h"
    assert message.command == "PRIVMSG"
    assert message.params == ("#chan", "hello  world")


def test_parse_lowercase_command_and_extra_spaces() -> None:
    assert parse("join   #a   #b").params == ("#a", "#b")
    assert parse("join   #a").command == "JOIN"


def test_parse_tags() -> None:
    message = parse("@time=2024-01-01T00:00:00.000Z;+draft/react=a\\sb\\:c;flag :s CMD x")
    assert message.tags == {"time": "2024-01-01T00:00:00.000Z", "+draft/react": "a b;c", "flag": None}


@pytest.mark.parametrize("line", ["", "   ", ":only.source", "@a=b", "12 x", "NOT?VALID x", "PRIVMSG a\0b"])
def test_parse_rejects(line: str) -> None:
    with pytest.raises(ParseError):
        parse(line)


def test_serialize_roundtrip() -> None:
    message = Message("PRIVMSG", ("#chan", "hello world"), "n!u@h", {"+a": "x y;z", "b": None})
    assert message.serialize() == "@+a=x\\sy\\:z;b :n!u@h PRIVMSG #chan :hello world"
    assert parse(message.serialize()) == message


def test_serialize_trailing_colon_rules() -> None:
    assert Message("X", ("a", "")).serialize() == "X a :"
    assert Message("X", ("a", ":b")).serialize() == "X a ::b"
    assert Message("X", ("a", "b")).serialize() == "X a b"


def test_serialize_cannot_inject_lines() -> None:
    line = Message("PRIVMSG", ("#a", "hi\r\nQUIT :x")).serialize()
    assert "\r" not in line and "\n" not in line


def test_serialize_middle_param_with_space_is_an_error() -> None:
    with pytest.raises(ValueError, match="last one"):
        Message("X", ("a b", "c")).serialize()


def test_serialize_truncates_to_512_bytes() -> None:
    line = Message("PRIVMSG", ("#a", "é" * 400)).serialize()
    assert len(line.encode()) <= 510
    line.encode().decode()  # still valid UTF-8


def test_truncate_utf8_never_splits_characters() -> None:
    assert truncate_utf8("aé", 2) == "a"
    assert truncate_utf8("abc", 10) == "abc"


def test_fold_is_ascii_only() -> None:
    assert fold("ÀBC[]") == "Àbc[]"


def test_valid_names() -> None:
    assert valid_nick("alice") and valid_nick("[bot]") and valid_nick("a-b_c")
    assert not valid_nick("1a") and not valid_nick("-a") and not valid_nick("a b") and not valid_nick("")
    assert valid_channel("#chan") and valid_channel("&local") and valid_channel("#ünï")
    assert (
        not valid_channel("#") and not valid_channel("chan") and not valid_channel("#a,b") and not valid_channel("#a b")
    )


def test_masks() -> None:
    assert mask_matches("*!*@1.2.3.*", "bob!~b@1.2.3.4")
    assert mask_matches("B?B!*@*", "bob!~b@host")
    assert not mask_matches("bob!*@*", "bobby!~b@host")
    assert normalize_mask("bob") == "bob!*@*"
    assert normalize_mask("*@host") == "*!*@host"
    assert normalize_mask("bob!~b") == "bob!~b@*"


def test_mask_matching_does_not_blow_up() -> None:
    assert not mask_matches("*a" * 30 + "b", "a" * 200)


def test_redact_secrets() -> None:
    assert redact_secrets("PASS hunter2") == "PASS ***"
    assert redact_secrets("@a=b :n!u@h PASS hunter2") == "@a=b :n!u@h PASS ***"
    assert redact_secrets("AUTHENTICATE dGVzdA==") == "AUTHENTICATE ***"
    assert redact_secrets("PRIVMSG NickServ :IDENTIFY secret") == "PRIVMSG NickServ :IDENTIFY ***"
    assert redact_secrets("PRIVMSG NickServ :HELP") == "PRIVMSG NickServ :HELP"
    assert redact_secrets(b"PASS x") == "PASS ***"


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def test_failure_limiter() -> None:
    clock = Clock()
    limiter = FailureLimiter(3, 100, clock)
    for _ in range(2):
        limiter.fail("ip")
    assert limiter.retry_after("ip") == 0
    limiter.fail("ip")
    assert limiter.retry_after("ip") == 100
    clock.now = 60
    assert limiter.retry_after("ip") == 40
    assert limiter.retry_after("other") == 0
    clock.now = 101
    assert limiter.retry_after("ip") == 0


def test_failure_limiter_clear_and_multiple_keys() -> None:
    limiter = FailureLimiter(1, 10, Clock())
    limiter.fail("a")
    assert limiter.retry_after("a", "b") == 10
    limiter.clear("a")
    assert limiter.retry_after("a", "b") == 0


def test_token_bucket() -> None:
    clock = Clock()
    bucket = TokenBucket(3, 1.0, clock)
    assert [bucket.take() for _ in range(4)] == [True, True, True, False]
    clock.now = 2
    assert bucket.take() and bucket.take() and not bucket.take()


def test_config_toml_then_environment(tmp_path) -> None:  # type: ignore[no-untyped-def]
    file = tmp_path / "c.toml"
    file.write_text('host = "irc.example"\nport = 7000\nplugin_dirs = ["a", "b"]\n[plugins.thing]\nkey = 1\n')
    config = Config.load(file, {"PORT": "7001", "LOGLEVEL": "debug", "TEST_PLUGINS": "yes"})
    assert (config.host, config.port, config.loglevel, config.load_test_plugins) == ("irc.example", 7001, "debug", True)
    assert [p.name for p in config.plugin_dirs] == ["a", "b"]
    assert config.plugins == {"thing": {"key": 1}}


@pytest.mark.parametrize(
    "toml",
    ["bogus = 1", 'port = "x"', "timeout = 3\nping_timeout = 5", "tls_port = 6697", 'loglevel = "loud"', "host = ["],
)
def test_config_errors(tmp_path, toml: str) -> None:  # type: ignore[no-untyped-def]
    file = tmp_path / "c.toml"
    file.write_text(toml)
    with pytest.raises(ConfigError):
        Config.load(file, {})


def test_config_missing_explicit_file(tmp_path) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ConfigError):
        Config.load(tmp_path / "missing.toml", {})


def test_default_config_is_written_once_and_changes_nothing(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from ellinetircd.config import write_default_config

    file = tmp_path / "ellinetircd.toml"
    assert write_default_config(file)
    text = file.read_text()
    assert text.startswith("# ElliNetIRCd configuration")
    assert all(line.startswith("#") or not line.strip() for line in text.splitlines())  # everything is commented out
    assert Config.load(file, {}).port == Config().port

    file.write_text("port = 7000\n")
    assert not write_default_config(file)  # never overwrites
    assert file.read_text() == "port = 7000\n"


def test_default_config_in_a_read_only_folder_is_not_fatal(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from ellinetircd.config import write_default_config

    assert not write_default_config(tmp_path / "missing-folder" / "ellinetircd.toml")


def test_server_name_always_has_a_dot() -> None:
    from ellinetircd.config import server_name

    assert server_name("irc.example.org") == "irc.example.org"
    assert server_name("ellinet13-pc") == "ellinet13-pc.local"
    assert server_name("localhost") == "localhost.local"
