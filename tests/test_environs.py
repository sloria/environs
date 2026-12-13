import datetime as dt
import logging
import os
import pathlib
import typing
import urllib.parse
import uuid
from decimal import Decimal
from enum import Enum, StrEnum, auto

import dj_database_url
import dj_email_url
import django_cache_url
import marshmallow as ma
import pytest
from marshmallow import fields

import environs
from environs import validate

HERE = pathlib.Path(__file__).parent


@pytest.fixture
def set_env(monkeypatch):
    def _set_env(envvars):
        for key, val in envvars.items():
            monkeypatch.setenv(key, val)

    return _set_env


@pytest.fixture
def env():
    return environs.Env()


class FauxTestError(Exception):
    pass


class Day(Enum):
    SUNDAY = 1
    MONDAY = 2
    TUESDAY = 3


class Color(StrEnum):
    RED = auto()
    GREEN = auto()


class TestCasting:
    def test_call(self, set_env, env: environs.Env):
        set_env({"STR": "foo", "INT": "42"})
        assert env("STR") == "foo"
        assert env("NOT_SET", "mydefault") == "mydefault"
        with pytest.raises(
            environs.EnvError,
            match=r'Environment variable "NOT_SET" not set',
        ):
            assert env("NOT_SET")

    def test_call_with_default(self, env: environs.Env):
        assert env("NOT_SET", default="mydefault") == "mydefault"
        assert env("NOT_SET", "mydefault") == "mydefault"
        assert env("NOT_SET", None) is None

    def test_missing_variable_raises_not_set_error(self, env: environs.Env):
        with pytest.raises(environs.EnvNotSetError) as excinfo:
            env.str("NOT_SET")

        assert isinstance(excinfo.value, environs.EnvError)

    def test_basic(self, set_env, env: environs.Env):
        set_env({"STR": "foo"})
        assert env.str("STR") == "foo"

    def test_empty_str(self, set_env, env: environs.Env):
        set_env({"STR": ""})
        assert env.str("STR") == ""

    def test_int_cast(self, set_env, env: environs.Env):
        set_env({"INT": "42"})
        assert env.int("INT") == 42

    def test_invalid_int(self, set_env, env: environs.Env):
        set_env({"INT": "invalid"})
        with pytest.raises(
            environs.EnvValidationError,
            match=r'Environment variable "INT" invalid',
        ) as excinfo:
            env.int("INT")
        exc = excinfo.value
        assert "Not a valid integer." in exc.error_messages

    def test_float_cast(self, set_env, env: environs.Env):
        set_env({"FLOAT": "33.3"})
        assert env.float("FLOAT") == 33.3

    def test_list_cast(self, set_env, env: environs.Env):
        set_env({"LIST": "1,2,3"})
        assert env.list("LIST") == ["1", "2", "3"]

    def test_list_with_default_from_list(self, env: environs.Env):
        assert env.list("LIST", ["1"]) == ["1"]

    # https://github.com/sloria/environs/issues/270
    def test_list_with_default_list_and_subcast(self, env: environs.Env):
        expected = [("a", "b"), ("b", "c")]
        assert (
            env.list("LIST", expected, subcast=lambda s: tuple(s.split(":"))) == expected
        )

    # https://github.com/sloria/environs/issues/298
    def test_list_with_default_none(self, env: environs.Env):
        assert env.list("LIST", default=None) is None

    def test_list_with_subcast(self, set_env, env: environs.Env):
        set_env({"LIST": "1,2,3"})
        assert env.list("LIST", subcast=int) == [1, 2, 3]
        assert env.list("LIST", subcast=float) == [1.0, 2.0, 3.0]

    def test_list_with_empty_env_and_subcast(self, set_env, env: environs.Env):
        set_env({"LIST": ""})
        assert env.list("LIST", subcast=int) == []
        assert env.list("LIST", subcast=float) == []

    def test_bool(self, set_env, env: environs.Env):
        set_env({"TRUTHY": "1", "FALSY": "0"})
        assert env.bool("TRUTHY") is True
        assert env.bool("FALSY") is False

        set_env({"TRUTHY2": "True", "FALSY2": "False"})
        assert env.bool("TRUTHY2") is True
        assert env.bool("FALSY2") is False

    def test_list_with_spaces(self, set_env, env: environs.Env):
        set_env({"LIST": " 1,  2,3"})
        assert env.list("LIST", subcast=int) == [1, 2, 3]

    def test_list_with_spaces_as_delimiter(self, set_env, env: environs.Env):
        set_env({"LIST": "a b c"})
        assert env.list("LIST", delimiter=" ") == ["a", "b", "c"]

    def test_dict(self, set_env, env: environs.Env):
        set_env({"DICT": "key1=1,key2=2"})
        assert env.dict("DICT") == {"key1": "1", "key2": "2"}

    def test_dict_with_spaces_as_delimiter(self, set_env, env: environs.Env):
        set_env({"DICT": "key1=1 key2=2"})
        assert env.dict("DICT", delimiter=" ") == {"key1": "1", "key2": "2"}

    def test_dict_with_colon_key_value_delimiter(self, set_env, env: environs.Env):
        set_env({"DICT": "key1:1,key2:2"})
        assert env.dict("DICT", key_value_delimiter=":") == {"key1": "1", "key2": "2"}

    def test_dict_with_subcast_values(self, set_env, env: environs.Env):
        set_env({"DICT": "key1=1,key2=2"})
        assert env.dict("DICT", subcast_values=int) == {"key1": 1, "key2": 2}

    def test_dict_without_subcast_keys(self, set_env, env: environs.Env):
        set_env({"DICT": "1=value1,2=value2"})
        assert env.dict("DICT") == {"1": "value1", "2": "value2"}

    def test_dict_with_subcast_keys(self, set_env, env: environs.Env):
        set_env({"DICT": "1=value1,2=value2"})
        assert env.dict("DICT", subcast_keys=int) == {1: "value1", 2: "value2"}

    def test_custom_subcast_list(self, set_env, env: environs.Env):
        class CustomTuple(ma.fields.Field):
            def _deserialize(self, value: str, *args, **kwargs):
                return tuple(value[1:-1].split(":"))

        def custom_tuple(value: str):
            return tuple(value[1:-1].split(":"))

        set_env({"LIST": "(127.0.0.1:26380),(127.0.0.1:26379)"})
        assert env.list("LIST", subcast=CustomTuple) == [
            ("127.0.0.1", "26380"),
            ("127.0.0.1", "26379"),
        ]
        assert env.list("LIST", subcast=custom_tuple) == [
            ("127.0.0.1", "26380"),
            ("127.0.0.1", "26379"),
        ]

    def test_custom_subcast_keys_values(self, set_env, env: environs.Env):
        def custom_tuple(value: str):
            return tuple(value.split(":"))

        set_env({"DICT": "1:1=foo:bar"})
        assert env.dict(
            "DICT",
            subcast_keys=custom_tuple,
            subcast_values=custom_tuple,
        ) == {("1", "1"): ("foo", "bar")}

    def test_dict_with_dict_default(self, env: environs.Env):
        assert env.dict("DICT", {"key1": "1"}) == {"key1": "1"}

    def test_dict_with_equal(self, set_env, env: environs.Env):
        set_env({"DICT": "expr1=1 < 2,expr2=(1+1) = 2"})
        assert env.dict("DICT") == {"expr1": "1 < 2", "expr2": "(1+1) = 2"}

    def test_decimal_cast(self, set_env, env: environs.Env):
        set_env({"DECIMAL": "12.34"})
        assert env.decimal("DECIMAL") == Decimal("12.34")

    def test_missing_raises_error(self, env: environs.Env):
        with pytest.raises(environs.EnvError) as exc:
            env.str("FOO")
        assert exc.value.args[0] == 'Environment variable "FOO" not set'

    def test_default_set(self, env: environs.Env):
        assert env.str("FOO", default="foo") == "foo"
        # Passed positionally
        assert env.str("FOO", "foo") == "foo"
        assert env.str("FOO", None) is None

    def test_json_cast(self, set_env, env: environs.Env):
        set_env({"JSON": '{"foo": "bar", "baz": [1, 2, 3]}'})
        assert env.json("JSON") == {"foo": "bar", "baz": [1, 2, 3]}

    def test_invalid_json_raises_error(self, set_env, env: environs.Env):
        set_env({"JSON": "foo"})
        with pytest.raises(environs.EnvError) as exc:
            env.json("JSON")
        assert "Not valid JSON." in exc.value.args[0]

    def test_json_default(self, set_env, env: environs.Env):
        assert env.json("JSON", {"foo": "bar"}) == {"foo": "bar"}
        assert env.json("JSON", ["foo", "bar"]) == ["foo", "bar"]

    def test_datetime_cast(self, set_env, env: environs.Env):
        dtime = dt.datetime.now(dt.UTC)
        set_env({"DTIME": dtime.isoformat()})
        result = env.datetime("DTIME")
        assert type(result) is dt.datetime
        assert result.year == dtime.year
        assert result.month == dtime.month
        assert result.day == dtime.day

    def test_date_cast(self, set_env, env: environs.Env):
        date = dt.date.today()
        set_env({"DATE": date.isoformat()})
        assert env.date("DATE") == date

    @pytest.mark.parametrize(
        ("method_name", "value"),
        [
            pytest.param("date", dt.date(2020, 1, 1), id="date"),
            pytest.param("datetime", dt.datetime(2020, 1, 1, 1, 2, 3), id="datetime"),
            pytest.param("time", dt.time(1, 2, 3), id="time"),
        ],
    )
    def test_default_set_to_internal_type(
        self,
        env: environs.Env,
        method_name: str,
        value,
    ):
        method = getattr(env, method_name)
        assert method("NOTFOUND", value) == value

    def test_url_with_parseresult_default(self, env: environs.Env):
        default = urllib.parse.urlparse("https://example.com")
        result = env.url("UNSET_URL", default=default)
        assert result == default
        assert isinstance(result, urllib.parse.ParseResult)

    def test_none_default_unchanged(self, env: environs.Env):
        assert env.int("UNSET_NONE1", default=None) is None
        assert env.list("UNSET_NONE2", default=None) is None
        assert env.timedelta("UNSET_NONE3", default=None) is None

    def test_timedelta_cast(self, set_env, env: environs.Env):
        # marshmallow preserves float values as microseconds
        set_env({"TIMEDELTA": "42.9"})
        assert env.timedelta("TIMEDELTA") == dt.timedelta(
            seconds=42,
            microseconds=900000,
        )
        # seconds as integer
        set_env({"TIMEDELTA": "0"})
        assert env.timedelta("TIMEDELTA") == dt.timedelta()
        set_env({"TIMEDELTA": "42"})
        assert env.timedelta("TIMEDELTA") == dt.timedelta(seconds=42)
        set_env({"TIMEDELTA": "-42"})
        assert env.timedelta("TIMEDELTA") == dt.timedelta(seconds=-42)

        # GEP-2257 durations
        # seconds as duration string
        set_env({"TIMEDELTA": "0s"})
        assert env.timedelta("TIMEDELTA") == dt.timedelta()
        set_env({"TIMEDELTA": "42s"})
        assert env.timedelta("TIMEDELTA") == dt.timedelta(seconds=42)
        set_env({"TIMEDELTA": "-42s"})
        assert env.timedelta("TIMEDELTA") == dt.timedelta(seconds=-42)
        # whitespaces, units subselection (but descending ordering)
        set_env({"TIMEDELTA": " 42 d \t -42s "})
        assert env.timedelta("TIMEDELTA") == dt.timedelta(days=42, seconds=-42)
        # unicode µs (in addition to us below)
        set_env({"TIMEDELTA": "42µs"})
        assert env.timedelta("TIMEDELTA") == dt.timedelta(microseconds=42)
        # all supported units
        set_env({"TIMEDELTA": "42w 42d 42h 42m 42s 42ms 42us"})
        assert env.timedelta("TIMEDELTA") == dt.timedelta(
            weeks=42,
            days=42,
            hours=42,
            minutes=42,
            seconds=42,
            milliseconds=42,
            microseconds=42,
        )
        # empty string not allowed
        set_env({"TIMEDELTA": ""})
        with pytest.raises(environs.EnvError):
            env.timedelta("TIMEDELTA")
        # empty string with whitespace not allowed
        set_env({"TIMEDELTA": " "})
        with pytest.raises(environs.EnvError):
            env.timedelta("TIMEDELTA")
        set_env({"TIMEDELTA": "4.2s"})
        with pytest.raises(environs.EnvError):
            env.timedelta("TIMEDELTA")
        # explicit format
        set_env({"TIMEDELTA": "42s"})
        assert env.timedelta("TIMEDELTA", format="gep2257") == dt.timedelta(seconds=42)

        # ISO 8601 durations
        set_env({"TIMEDELTA": "P2W"})
        assert env.timedelta("TIMEDELTA", format="iso8601") == dt.timedelta(weeks=2)
        set_env({"TIMEDELTA": "-P1W"})
        assert env.timedelta("TIMEDELTA", format="iso8601") == dt.timedelta(weeks=-1)
        set_env({"TIMEDELTA": "P3DT4H"})
        assert env.timedelta("TIMEDELTA", format="iso8601") == dt.timedelta(
            days=3, hours=4
        )
        set_env({"TIMEDELTA": "PT4.2S"})
        assert env.timedelta("TIMEDELTA", format="iso8601") == dt.timedelta(
            seconds=4,
            microseconds=200000,
        )
        set_env({"TIMEDELTA": "-P1DT2H"})
        assert env.timedelta("TIMEDELTA", format="iso8601") == dt.timedelta(
            days=-1, hours=-2
        )
        set_env({"TIMEDELTA": "PT0S"})
        assert env.timedelta("TIMEDELTA", format="iso8601") == dt.timedelta()

    def test_time_cast(self, set_env, env: environs.Env):
        set_env({"TIME": "10:30"})
        assert env.time("TIME") == dt.time(hour=10, minute=30, second=0)

    def test_uuid_cast(self, set_env, env: environs.Env):
        uid = uuid.uuid1()
        set_env({"UUID": str(uid)})
        assert env.uuid("UUID") == uid

        assert env.uuid("NOT_SET", uid) == uid

    def test_url_cast(self, set_env, env: environs.Env):
        set_env({"URL": "http://stevenloria.com/projects/?foo=42"})
        res = env.url("URL")
        assert isinstance(res, urllib.parse.ParseResult)

    def test_url_db_cast(self, env: environs.Env, set_env):
        mongodb_url = "mongodb://user:pass@mongo.example.local/db?authSource=admin"
        set_env({"MONGODB_URL": mongodb_url})
        # FIXME: Fix typing of FieldMethod to accept
        # all the underlying field's constructor arguments
        res = env.url(  # type: ignore[call-overload]
            "MONGODB_URL",
            schemes={"mongodb", "mongodb+srv"},
            require_tld=False,
        )
        assert isinstance(res, urllib.parse.ParseResult)

    def test_path_cast(self, set_env, env: environs.Env):
        set_env({"PTH": "/home/sloria"})
        res = env.path("PTH")
        assert isinstance(res, pathlib.Path)

    def test_path_default_value(self, env: environs.Env):
        default_value = pathlib.Path("/home/sloria")
        res = env.path("MISSING_ENV", default_value)
        assert isinstance(res, pathlib.Path)
        assert res == default_value

    def test_log_level_cast(self, set_env, env: environs.Env):
        set_env(
            {
                "LOG_LEVEL": "WARNING",
                "LOG_LEVEL_INT": str(logging.WARNING),
                "LOG_LEVEL_LOWER": "info",
            },
        )
        assert env.log_level("LOG_LEVEL_INT") == logging.WARNING
        assert env.log_level("LOG_LEVEL") == logging.WARNING
        assert env.log_level("LOG_LEVEL_LOWER") == logging.INFO

    def test_invalid_log_level(self, set_env, env: environs.Env):
        set_env({"LOG_LEVEL": "INVALID", "LOG_LEVEL_BAD": "getLogger"})
        with pytest.raises(environs.EnvError) as excinfo:
            env.log_level("LOG_LEVEL")
        assert "Not a valid log level" in excinfo.value.args[0]
        with pytest.raises(environs.EnvError) as excinfo:
            env.log_level("LOG_LEVEL_BAD")
        assert "Not a valid log level" in excinfo.value.args[0]

    @pytest.mark.parametrize("url", ["foo", "42", "foo@bar"])
    def test_invalid_url(self, url, set_env, env: environs.Env):
        set_env({"URL": url})
        with pytest.raises(environs.EnvError) as excinfo:
            env.url("URL")
        assert 'Environment variable "URL" invalid' in excinfo.value.args[0]

    def test_enum_cast(self, set_env, env: environs.Env):
        set_env({"DAY": "SUNDAY"})
        assert env.enum("DAY", enum=Day) == Day.SUNDAY

    def test_enum_by_value_true(self, set_env, env: environs.Env):
        set_env({"COLOR": "GREEN"})
        with pytest.raises(
            environs.EnvError,
            match=r'Environment variable "COLOR" invalid:',
        ):
            assert env.enum("COLOR", enum=Color, by_value=True)
        set_env({"COLOR": "green"})
        assert env.enum("COLOR", enum=Color, by_value=True) == Color.GREEN

    def test_enum_by_value_field(self, set_env, env: environs.Env):
        set_env({"DAY": "SUNDAY"})
        with pytest.raises(
            environs.EnvError,
            match=r'Environment variable "DAY" invalid:',
        ):
            assert env.enum("DAY", enum=Day, by_value=fields.Int())
        set_env({"DAY": "1"})
        assert env.enum("DAY", enum=Day, by_value=fields.Int()) == Day.SUNDAY

    def test_invalid_enum(self, set_env, env: environs.Env):
        set_env({"DAY": "suNDay"})
        with pytest.raises(
            environs.EnvError,
            match=r"Must be one of: SUNDAY, MONDAY, TUESDAY",
        ):
            assert env.enum("DAY", enum=Day)

    def test_enum_default(self, env: environs.Env):
        assert env.enum("NOTFOUND", enum=Day, default=Day.SUNDAY) == Day.SUNDAY


class TestEnvFileReading:
    def test_read_env(self, env: environs.Env):
        if "STRING" in os.environ:
            os.environ.pop("STRING")
        assert env("STRING", "default") == "default"  # sanity check
        result = env.read_env()
        assert result is True
        assert env("STRING") == "foo"
        assert env.list("LIST") == ["wat", "wer", "wen"]
        assert env("EXPANDED") == "foo"

    def test_read_env_returns_false_if_file_not_found(self, env: environs.Env):
        result = env.read_env(HERE / ".does_not_exist")
        assert result is False

    # Regression test for https://github.com/sloria/environs/issues/96
    def test_read_env_recurse(self, env: environs.Env):
        if "CUSTOM_STRING" in os.environ:
            os.environ.pop("CUSTOM_STRING")
        assert env("CUSTOM_STRING", "default") == "default"  # sanity check
        env.read_env(HERE / ".custom.env", recurse=True)
        assert env("CUSTOM_STRING") == "foo"

    def test_read_env_non_recurse(self, env: environs.Env):
        if "CUSTOM_STRING" in os.environ:
            os.environ.pop("CUSTOM_STRING")
        assert env("CUSTOM_STRING", "default") == "default"  # sanity check
        env.read_env(HERE / ".custom.env", recurse=False)
        assert env("CUSTOM_STRING") == "foo"

    def test_read_env_recurse_from_subfolder(self, env: environs.Env, monkeypatch):
        if "CUSTOM_STRING" in os.environ:
            os.environ.pop("CUSTOM_STRING")
        env.read_env(HERE / "subfolder" / ".custom.env", recurse=True)
        assert env("CUSTOM_STRING") == "foo"

    @pytest.mark.parametrize(
        "path",
        [".custom.env", (HERE / "subfolder" / ".custom.env")],
    )
    def test_read_env_recurse_start_from_subfolder(
        self,
        env: environs.Env,
        path,
        monkeypatch,
    ):
        if "CUSTOM_STRING" in os.environ:
            os.environ.pop("CUSTOM_STRING")
        monkeypatch.chdir(HERE / "subfolder")
        env.read_env(path, recurse=True)
        assert env("CUSTOM_STRING") == "foo"

    def test_read_env_directory(self, env: environs.Env):
        with pytest.raises(ValueError, match=r"path must be a filename"):
            assert env.read_env("tests")

    def test_read_env_return_path(self, env: environs.Env):
        path = env.read_env(return_path=True)
        env_path = str(HERE / ".env")
        assert path == env_path

    def test_read_env_return_path_with_dotenv_in_working_dir(self, env: environs.Env):
        working_dir = pathlib.Path(os.getcwd())
        temp_env = working_dir / ".env"
        try:
            # Create an empty .env file in working dir
            temp_env.touch()
            path = env.read_env(return_path=True)
        finally:
            if temp_env.exists():
                temp_env.unlink()

        env_path = str(HERE / ".env")
        assert path == env_path

    def test_read_env_return_path_if_env_not_found(self, env: environs.Env):
        env_path = HERE / ".env"
        temp_env = HERE / ".env.bak"
        try:
            env_path.rename(temp_env)
            path = env.read_env(return_path=True)
            assert path is None
        finally:
            # Restore .env file
            if temp_env.exists():
                temp_env.rename(env_path)

    def test_read_env_does_not_mutate_os_environ(self, env: environs.Env):
        if "STRING" in os.environ:
            os.environ.pop("STRING")
        env.read_env()
        assert env("STRING") == "foo"
        assert "STRING" not in os.environ

    def test_read_env_os_environ_takes_precedence(self, env: environs.Env, monkeypatch):
        monkeypatch.setenv("STRING", "from_os")
        env.read_env()
        assert env("STRING") == "from_os"

    def test_read_env_os_environ_takes_precedence_with_override(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("A", "from_os")
        (tmp_path / "first.env").write_text("A=first\n")
        (tmp_path / "second.env").write_text("A=second\n")
        env = environs.Env()
        env.read_env(tmp_path / "first.env")
        env.read_env(tmp_path / "second.env", override=True)
        assert env("A") == "from_os"

    def test_read_env_override(self, tmp_path):
        (tmp_path / "first.env").write_text("A=first\n")
        (tmp_path / "second.env").write_text("A=second\n")
        env = environs.Env()
        env.read_env(tmp_path / "first.env")
        env.read_env(tmp_path / "second.env", override=True)
        assert env("A") == "second"

    def test_read_env_no_override(self, tmp_path):
        (tmp_path / "first.env").write_text("A=first\n")
        (tmp_path / "second.env").write_text("A=second\n")
        env = environs.Env()
        env.read_env(tmp_path / "first.env")
        env.read_env(tmp_path / "second.env")
        assert env("A") == "first"

    def test_read_env_expand_vars(self):
        env = environs.Env(expand_vars=True)
        env.read_env()
        assert env("EXPANDED") == "foo"

    def test_read_env_multiple_files(self, tmp_path):
        (tmp_path / "base.env").write_text("A=base_a\nB=base_b\n")
        (tmp_path / "override.env").write_text("B=override_b\nC=override_c\n")
        env = environs.Env()
        env.read_env(tmp_path / "base.env")
        env.read_env(tmp_path / "override.env", override=True)
        assert env("A") == "base_a"
        assert env("B") == "override_b"
        assert env("C") == "override_c"

    def test_env_instances_are_isolated(self, tmp_path):
        (tmp_path / "a.env").write_text("VAR=a\n")
        (tmp_path / "b.env").write_text("VAR=b\n")
        env_a = environs.Env()
        env_b = environs.Env()
        env_a.read_env(tmp_path / "a.env")
        env_b.read_env(tmp_path / "b.env")
        assert env_a("VAR") == "a"
        assert env_b("VAR") == "b"


def always_fail(value):
    raise environs.EnvError("something went wrong")


class TestValidation:
    def test_can_add_validator(self, set_env, env: environs.Env):
        set_env({"NUM": "3"})

        def validate(n):
            if n <= 3:
                raise environs.EnvError("Invalid value.")

        with pytest.raises(environs.EnvError) as excinfo:
            env.int("NUM", validate=validate)
        assert "Invalid value." in excinfo.value.args[0]

    def test_can_add_marshmallow_validator(self, set_env, env: environs.Env):
        set_env({"NODE_ENV": "invalid"})
        with pytest.raises(environs.EnvError):
            env("NODE_ENV", validate=validate.OneOf(["development", "production"]))

    def test_validator_can_raise_enverror(self, set_env, env: environs.Env):
        set_env({"NODE_ENV": "test"})
        with pytest.raises(environs.EnvError) as excinfo:
            env("NODE_ENV", validate=always_fail)
        assert "something went wrong" in excinfo.value.args[0]

    def test_failed_vars_are_not_serialized(self, set_env, env: environs.Env):
        set_env({"FOO": "42"})
        try:
            env("FOO", validate=always_fail)
        except environs.EnvError:
            pass
        assert "FOO" not in env.dump()


class TestCustomTypes:
    def test_add_parser(self, set_env, env: environs.Env):
        set_env({"URL": "test.test/"})

        def https_url(value):
            return "https://" + value

        env.add_parser("https_url", https_url)
        assert env.https_url("URL") == "https://test.test/"
        with pytest.raises(environs.EnvError) as excinfo:
            env.url("NOT_SET")
        assert excinfo.value.args[0] == 'Environment variable "NOT_SET" not set'

        assert env.https_url("NOT_SET", "default.test/") == "https://default.test/"

    def test_cannot_override_built_in_parser(self, set_env, env: environs.Env):
        def https_url(value):
            return "https://" + value

        with pytest.raises(environs.ParserConflictError):
            env.add_parser("url", https_url)

    def test_parser_for(self, set_env, env: environs.Env):
        set_env({"URL": "test.test/"})

        @env.parser_for("https_url")
        def https_url(value):
            return "https://" + value

        assert env.https_url("URL") == "https://test.test/"

        with pytest.raises(environs.EnvNotSetError) as excinfo:
            env.https_url("NOT_SET")
        assert excinfo.value.args[0] == 'Environment variable "NOT_SET" not set'

        assert env.https_url("NOT_SET", "default.test/") == "https://default.test/"

    def test_parser_function_can_take_extra_arguments(self, set_env, env: environs.Env):
        set_env({"ENV": "dev"})

        @env.parser_for("choice")
        def choice_parser(value, choices):
            if value not in choices:
                raise environs.EnvError("Invalid!")
            return value

        assert env.choice("ENV", choices=["dev", "prod"]) == "dev"

        set_env({"ENV": "invalid"})
        with pytest.raises(environs.EnvError):
            env.choice("ENV", choices=["dev", "prod"])

    def test_add_parser_from_field(self, set_env, env: environs.Env):
        class HTTPSURL(fields.Field):
            def _deserialize(self, value, *args, **kwargs):
                return "https://" + value

        env.add_parser_from_field("https_url", HTTPSURL)

        set_env({"URL": "test.test/"})
        assert env.https_url("URL") == "https://test.test/"

        with pytest.raises(environs.EnvError) as excinfo:
            env.https_url("NOT_SET")
        assert excinfo.value.args[0] == 'Environment variable "NOT_SET" not set'


class TestDumping:
    def test_dump(self, set_env, env: environs.Env):
        dtime = dt.datetime.now(dt.UTC)
        set_env(
            {
                "STR": "foo",
                "INT": "42",
                "DTIME": dtime.isoformat(),
                "URLPARSE": "http://stevenloria.com/projects/?foo=42",
                "PTH": "/home/sloria",
                "LOG_LEVEL": "WARNING",
            },
        )

        env.str("STR")
        env.int("INT")
        env.datetime("DTIME")
        env.url("URLPARSE")
        env.path("PTH")
        env.log_level("LOG_LEVEL")

        result = env.dump()
        assert result["STR"] == "foo"
        assert result["INT"] == 42
        assert "DTIME" in result
        assert type(result["DTIME"]) is str
        assert isinstance(result["URLPARSE"], str)
        assert result["URLPARSE"] == "http://stevenloria.com/projects/?foo=42"
        assert isinstance(result["PTH"], str)
        assert result["PTH"] == str(pathlib.Path("/home/sloria"))
        assert result["LOG_LEVEL"] == logging.WARNING

    def test_env_with_custom_parser(self, set_env, env: environs.Env):
        @env.parser_for("https_url")
        def https_url(value):
            return "https://" + value

        set_env({"URL": "test.test"})

        env.https_url("URL")

        assert env.dump() == {"URL": "https://test.test"}


def test_repr(set_env, env: environs.Env):
    env = environs.Env(eager=True, expand_vars=True)
    set_env({"FOO": "foo", "BAR": "42"})
    env.str("FOO")
    assert repr(env) == "<Env(eager=True, expand_vars=True)>"


def test_str(set_env, env: environs.Env):
    env = environs.Env(eager=True, expand_vars=True)
    set_env({"FOO": "foo", "BAR": "42"})
    env.str("FOO")
    assert str(env) == "<Env(eager=True, expand_vars=True)>"


def test_env_isolation(set_env):
    set_env({"FOO": "foo"})
    env1 = environs.Env()

    @env1.parser_for("foo")
    def foo(value):
        return value

    env2 = environs.Env()

    # env1 has a parser for foo, but env2 does not
    assert env1.foo("FOO") == "foo"
    with pytest.raises(AttributeError):
        env2.foo("FOO")


class TestPrefix:
    @pytest.fixture(autouse=True)
    def default_environ(self, set_env):
        set_env({"APP_STR": "foo", "APP_INT": "42"})

    def test_prefix_passed_to_constructor(self):
        env = environs.Env(prefix="APP_")
        assert env.str("STR") == "foo"
        assert env.int("INT") == 42
        assert env("NOT_FOUND", "mydefault") == "mydefault"

    def test_prefixed(self, env: environs.Env):
        with env.prefixed("APP_"):
            assert env.str("STR") == "foo"
            assert env.int("INT") == 42
            assert env("NOT_FOUND", "mydefault") == "mydefault"

    def test_dump_with_prefixed(self, env: environs.Env):
        with env.prefixed("APP_"):
            assert env.str("STR") == "foo"
            assert env.int("INT") == 42
            assert env("NOT_FOUND", "mydefault") == "mydefault"
        assert env.dump() == {
            "APP_STR": "foo",
            "APP_INT": 42,
            "APP_NOT_FOUND": "mydefault",
        }

    def test_error_message_for_prefixed_var(self, env: environs.Env):
        def validate(val):
            if val >= 42:
                raise environs.ValidationError("Invalid value.")

        with env.prefixed("APP_"):
            with pytest.raises(
                environs.EnvError,
                match=r'Environment variable "APP_INT" invalid',
            ):
                env.int("INT", validate=validate)


class TestNestedPrefix:
    @pytest.fixture(autouse=True)
    def default_environ(self, set_env):
        set_env({"APP_STR": "foo", "APP_NESTED_INT": "42"})

    def test_prefixed_with_prefix_set(self):
        env = environs.Env(prefix="APP_")
        assert env.str("STR") == "foo"
        with env.prefixed("NESTED_"):
            assert env.int("INT") == 42
            assert env("NOT_FOUND", "mydefault") == "mydefault"

    def test_nested_prefixed(self, env: environs.Env):
        with env.prefixed("APP_"):
            with env.prefixed("NESTED_"):
                assert env.int("INT") == 42
                assert env("NOT_FOUND", "mydefault") == "mydefault"
            assert env.str("STR") == "foo"
            assert env("NOT_FOUND", "mydefault") == "mydefault"

    def test_dump_with_nested_prefixed(self, env: environs.Env):
        with env.prefixed("APP_"):
            with env.prefixed("NESTED_"):
                assert env.int("INT") == 42
                assert env("NOT_FOUND", "mydefault") == "mydefault"
            assert env.str("STR") == "foo"
            assert env("NOT_FOUND", "mydefault") == "mydefault"
        assert env.dump() == {
            "APP_STR": "foo",
            "APP_NOT_FOUND": "mydefault",
            "APP_NESTED_INT": 42,
            "APP_NESTED_NOT_FOUND": "mydefault",
        }


class TestFailedNestedPrefix:
    @pytest.fixture(autouse=True)
    def default_environ(self, set_env):
        set_env({"APP_STR": "foo", "APP_NESTED_INT": "42"})

    def test_failed_nested_prefixed(self, env: environs.Env):
        # define repeated prefixed steps
        def nested_prefixed(env, *, fail=False):
            with env.prefixed("APP_"):
                with env.prefixed("NESTED_"):
                    assert env.int("INT") == 42
                    assert env("NOT_FOUND", "mydefault") == "mydefault"
                assert env.str("STR") == "foo"
                assert env("NOT_FOUND", "mydefault") == "mydefault"
                if fail:
                    raise FauxTestError

        try:
            nested_prefixed(env, fail=True)
        except FauxTestError:
            nested_prefixed(env, fail=False)

    def test_failed_dump_with_nested_prefixed(self, env: environs.Env):
        # define repeated prefixed steps
        def dump_with_nested_prefixed(env, *, fail=False):
            with env.prefixed("APP_"):
                with env.prefixed("NESTED_"):
                    assert env.int("INT") == 42
                    assert env("NOT_FOUND", "mydefault") == "mydefault"
                assert env.str("STR") == "foo"
                assert env("NOT_FOUND", "mydefault") == "mydefault"
                if fail:
                    raise FauxTestError
            assert env.dump() == {
                "APP_STR": "foo",
                "APP_NOT_FOUND": "mydefault",
                "APP_NESTED_INT": 42,
                "APP_NESTED_NOT_FOUND": "mydefault",
            }

        try:
            dump_with_nested_prefixed(env, fail=True)
        except FauxTestError:
            dump_with_nested_prefixed(env, fail=False)


class TestDjango:
    def test_dj_db_url(self, env: environs.Env, set_env):
        db_url = "postgresql://localhost:5432/mydb"

        # Default is expected to be unparsed
        res = env.dj_db_url("DATABASE_URL", default=db_url)
        assert res == dj_database_url.parse(db_url)

        set_env({"DATABASE_URL": db_url})
        res = env.dj_db_url("DATABASE_URL")
        assert res == dj_database_url.parse(db_url)

    def test_dj_db_url_passes_kwargs(self, env: environs.Env, set_env):
        db_url = "postgresql://localhost:5432/mydb"
        set_env({"DATABASE_URL": db_url})
        res = env.dj_db_url("DATABASE_URL", conn_max_age=600)
        assert res == dj_database_url.parse(db_url, conn_max_age=600)

    def test_dj_email_url(self, env: environs.Env, set_env):
        email_url = "smtp://user@domain.com:pass@smtp.example.com:465/?ssl=True"

        # Default is expected to be unparsed
        res = env.dj_email_url("EMAIL_URL", default=email_url)
        assert res == dj_email_url.parse(email_url)

        set_env({"EMAIL_URL": email_url})
        res = env.dj_email_url("EMAIL_URL")
        assert res == dj_email_url.parse(email_url)

    def test_dj_cache_url(self, env: environs.Env, set_env):
        cache_url = "redis://redis:6379/0"

        # Default is expected to be unparsed
        res = env.dj_cache_url("CACHE_URL", default=cache_url)
        assert res == django_cache_url.parse(cache_url)

        set_env({"CACHE_URL": cache_url})
        res = env.dj_cache_url("CACHE_URL")
        assert res == django_cache_url.parse(cache_url)


class TestDeferredValidation:
    @pytest.fixture
    def env(self):
        return environs.Env(eager=False)

    def test_valid(self, env: environs.Env, set_env):
        set_env({"STR": "foo", "INT": "42"})
        str_val = env.str("STR")
        int_val = env.int("INT")
        env.seal()
        assert str_val == "foo"
        assert int_val == 42

    def test_validation(self, env: environs.Env, set_env):
        set_env({"INT": "invalid", "DTIME": "notadatetime"})
        env.int("INT")
        env.datetime("DTIME")
        env.str("REQUIRED")
        with pytest.raises(environs.EnvValidationError) as excinfo:
            env.seal()
        exc = excinfo.value
        msg = exc.args[0]
        assert "REQUIRED" in msg
        assert "INT" in msg
        assert "DTIME" in msg
        assert "REQUIRED" in exc.error_messages
        assert "INT" in exc.error_messages
        assert "DTIME" in exc.error_messages

    def test_invalid_value_returns_none(self, env: environs.Env, set_env):
        set_env(
            {
                "INT": "not-an-int",
                "TTL": "-2",
                "MYLIST": "a,b,c",
            },
        )
        assert env.int("INT") is None
        assert env.int("TTL", validate=validate.Range(min=0, max=100)) is None
        assert env.list("MYLIST", validate=validate.Length(min=10)) is None
        with pytest.raises(environs.EnvValidationError):
            env.seal()

    def test_deferred_required_validation(self, env: environs.Env):
        env.int("STR")
        env.int("INT")
        env.datetime("DTIME")
        with pytest.raises(environs.EnvValidationError) as excinfo:
            env.seal()
        exc = excinfo.value
        assert exc.error_messages == {
            "STR": ["Environment variable not set."],
            "INT": ["Environment variable not set."],
            "DTIME": ["Environment variable not set."],
        }

    def test_cannot_add_after_seal(self, env: environs.Env, set_env):
        set_env({"STR": "foo", "INT": "42"})
        env.str("STR")
        env.seal()
        with pytest.raises(
            environs.EnvSealedError,
            match=r"Env has already been sealed",
        ):
            env.int("INT")

    def test_custom_parser_not_called_after_seal(self, env: environs.Env, set_env):
        set_env({"URL": "test.test/"})

        @env.parser_for("https_url")
        def https_url(value):
            return "https://" + value

        env.seal()
        with pytest.raises(
            environs.EnvSealedError,
            match=r"Env has already been sealed",
        ):
            env.https_url("URL")

    # Regression tests for https://github.com/sloria/environs/issues/121
    def test_dj_db_url_with_deferred_validation_missing(self, env: environs.Env):
        env.dj_db_url("DATABASE_URL")
        with pytest.raises(environs.EnvValidationError) as excinfo:
            env.seal()

        exc = excinfo.value
        assert exc.error_messages == {"DATABASE_URL": ["Environment variable not set."]}

    def test_dj_db_url_with_deferred_validation_invalid(
        self,
        env: environs.Env,
        set_env,
    ):
        set_env({"DATABASE_URL": "invalid://"})
        env.dj_db_url("DATABASE_URL")
        with pytest.raises(environs.EnvValidationError) as excinfo:
            env.seal()
        exc = excinfo.value
        assert exc.error_messages == {"DATABASE_URL": ["Not a valid database URL."]}

    def test_dj_email_url_with_deferred_validation_missing(self, env: environs.Env):
        env.dj_email_url("EMAIL_URL")
        with pytest.raises(environs.EnvValidationError) as excinfo:
            env.seal()
        exc = excinfo.value
        assert exc.error_messages == {"EMAIL_URL": ["Environment variable not set."]}

    def test_dj_cache_url_with_deferred_validation_missing(self, env: environs.Env):
        env.dj_cache_url("CACHE_URL")
        with pytest.raises(environs.EnvValidationError) as excinfo:
            env.seal()

        exc = excinfo.value
        assert exc.error_messages == {"CACHE_URL": ["Environment variable not set."]}

    def test_dj_cache_url_with_deferred_validation_invalid(
        self,
        env: environs.Env,
        set_env,
    ):
        set_env({"CACHE_URL": "invalid://"})
        env.dj_cache_url("CACHE_URL")
        with pytest.raises(environs.EnvValidationError) as excinfo:
            env.seal()
        exc = excinfo.value
        assert exc.error_messages == {"CACHE_URL": ['Unknown backend: "invalid"']}

    def test_custom_parser_with_deferred_validation_missing(self, env: environs.Env):
        @env.parser_for("always_fail")
        def always_fail(value):
            raise environs.EnvError("Invalid!")

        env.always_fail("MY_VAR")

        with pytest.raises(environs.EnvValidationError) as excinfo:
            env.seal()
        exc = excinfo.value
        assert exc.error_messages == {"MY_VAR": ["Environment variable not set."]}

    def test_custom_parser_with_deferred_validation_invalid(
        self,
        env: environs.Env,
        set_env,
    ):
        set_env({"MY_VAR": "foo"})

        @env.parser_for("always_fail")
        def always_fail(value):
            raise environs.EnvError("Invalid!")

        assert env.always_fail("MY_VAR") is None

        with pytest.raises(environs.EnvValidationError) as excinfo:
            env.seal()
        exc = excinfo.value
        assert exc.error_messages == {"MY_VAR": ["Invalid!"]}


class TestIgnoreEmpty:
    @pytest.fixture
    def env(self):
        return environs.Env(ignore_empty=True)

    @pytest.mark.parametrize("value", ["", "  "])
    def test_blank_uses_default(self, set_env, env: environs.Env, value):
        set_env({"STR": value, "INT": value, "PATH_VAR": value})
        assert env.str("STR", "default") == "default"
        assert env.int("INT", 42) == 42
        assert env.path("PATH_VAR", pathlib.Path("a.txt")) == pathlib.Path("a.txt")
        assert env.str("STR", None) is None

    def test_blank_required_is_missing(self, set_env, env: environs.Env):
        set_env({"STR": ""})
        with pytest.raises(environs.EnvError, match="not set"):
            env.str("STR")

    def test_blank_required_is_missing_deferred(self, set_env):
        env = environs.Env(eager=False, ignore_empty=True)
        set_env({"STR": ""})
        env.str("STR")
        with pytest.raises(environs.EnvValidationError) as excinfo:
            env.seal()
        assert "STR" in excinfo.value.error_messages

    def test_blank_from_env_file_uses_default(self, tmp_path, env: environs.Env):
        (tmp_path / ".env").write_text("IGNORE_EMPTY_FROM_FILE=\n")
        env.read_env(tmp_path / ".env")
        assert env.str("IGNORE_EMPTY_FROM_FILE", "default") == "default"

    def test_non_blank_is_read(self, set_env, env: environs.Env):
        set_env({"STR": " foo "})
        assert env.str("STR", "default") == " foo "

    def test_blank_is_read_by_default(self, set_env):
        set_env({"STR": ""})
        assert environs.Env().str("STR", "default") == ""

    def test_blank_expanded_var_uses_default(self, set_env):
        env = environs.Env(expand_vars=True, ignore_empty=True)
        set_env({"EMPTY": "", "PROXY": "${EMPTY}"})
        assert env.str("PROXY", "default") == "default"

    def test_blank_expanded_var_uses_fallback(self, set_env):
        env = environs.Env(expand_vars=True, ignore_empty=True)
        set_env({"EMPTY": "", "PROXY": "${EMPTY:-fallback}"})
        assert env.str("PROXY", "default") == "fallback"

    def test_blank_expansion_result_uses_default(self, set_env):
        env = environs.Env(expand_vars=True, ignore_empty=True)
        set_env({"PROXY": "${UNSET:-}"})
        assert env.str("PROXY", "default") == "default"

    def test_blank_var_inside_template_is_kept(self, set_env):
        env = environs.Env(expand_vars=True, ignore_empty=True)
        set_env({"PW": "", "URL": "postgres://u:${PW}@h/db"})
        assert env.str("URL") == "postgres://u:@h/db"

    def test_blank_list_uses_default(self, set_env, env: environs.Env):
        set_env({"LIST": ""})
        assert env.list("LIST", ["a"]) == ["a"]

    def test_blank_prefixed_uses_default(self, set_env, env: environs.Env):
        set_env({"APP_STR": ""})
        with env.prefixed("APP_"):
            assert env.str("STR", "default") == "default"

    def test_blank_custom_parser_uses_default(self, set_env, env: environs.Env):
        env.add_parser("upper", str.upper)
        set_env({"STR": ""})
        assert env.upper("STR", "default") == "DEFAULT"

    def test_blank_file_path_is_unset(self, set_env):
        set_env({"SECRET_FILE": " "})
        env = environs.FileAwareEnv(ignore_empty=True)
        assert env.str("SECRET", "default") == "default"

    def test_blank_file_uses_default(self, tmp_path, set_env):
        file = tmp_path / "secret"
        file.write_text("\n")
        set_env({"SECRET_FILE": str(file)})
        env = environs.FileAwareEnv(ignore_empty=True)
        assert env.str("SECRET", "default") == "default"


class TestExpandVars:
    @pytest.fixture
    def env(self):
        return environs.Env(expand_vars=True)

    def test_full_expand_vars(self, env: environs.Env, set_env):
        set_env(
            {
                "MAIN": "${SUBSTI}",
                "MAIN_INT": "${SUBS_INT}",
                "MAIN_DEF": "${SUBS_NOT_FOUND:-maindef}",
                "MAIN_INT_DEF": "${SUBS_NOT_FOUND_I:-454}",
                "MAIN_NEG_INT_DEF": "${SUBS_NOT_FOUND_I:--454}",
                "SUBSTI": "substivalue",
                "SUBS_INT": "48",
                "USE_DEFAULT": "${FOOBAR}",
                "UNDEFINED": "${MYVAR}",
            },
        )
        assert env.str("MAIN") == "substivalue"
        assert env.int("MAIN_INT") == 48
        assert env.str("MAIN_DEF") == "maindef"
        assert env.int("MAIN_INT_DEF") == 454
        assert env.int("MAIN_NEG_INT_DEF") == -454
        assert env.str("USE_DEFAULT", "main_default") == "main_default"

        with pytest.raises(
            environs.EnvError,
            match=r'Environment variable "MYVAR" not set',
        ):
            env.str("UNDEFINED")

    def test_multiple_expands(self, env: environs.Env, set_env):
        set_env(
            {
                "PGURL": "postgres://${USER:-sloria}:${PASSWORD:-secret}@localhost",
                "USER": "gnarvaja",
                "HELLOCOUNTRY": "Hello ${COUNTRY}",
                "COUNTRY": "Argentina",
                "HELLOWORLD": "Hello ${WORLD}",
            },
        )
        assert env.str("PGURL") == "postgres://gnarvaja:secret@localhost"
        assert env.str("HELLOCOUNTRY") == "Hello Argentina"

        with pytest.raises(
            environs.EnvError,
            match=r'Environment variable "WORLD" not set',
        ):
            env.str("HELLOWORLD")

    def test_recursive_expands(self, env: environs.Env, set_env):
        set_env(
            {
                "PGURL": "postgres://${PGUSER:-sloria}:${PGPASS:-secret}@localhost",
                "PGUSER": "${USER}",
                "USER": "gnarvaja",
            },
        )
        assert env.str("PGURL") == "postgres://gnarvaja:secret@localhost"

    def test_escaped_expand(self, env: environs.Env, set_env):
        set_env({"ESCAPED_EXPAND": r"\${ESCAPED}", "ESCAPED": "fail"})
        assert env.str("ESCAPED_EXPAND") == r"${ESCAPED}"

    def test_composite_types(self, env: environs.Env, set_env):
        set_env(
            {
                "ALLOWED_USERS": "god,${USER},root",
                "USER": "gnarvaja",
                "MYCLASS_KARGS": "foo=bar,wget_params=${WGET_PARAMS}",
                "WGET_PARAMS": '--header="Referer: https://radiocut.fm/"',
            },
        )
        assert env.list("ALLOWED_USERS") == ["god", "gnarvaja", "root"]
        assert env.dict("MYCLASS_KARGS") == {
            "foo": "bar",
            "wget_params": '--header="Referer: https://radiocut.fm/"',
        }

    def test_expand_var_at_start_with_trailing_content(self, env: environs.Env, set_env):
        """Regression test for https://github.com/sloria/environs/issues/359"""
        set_env(
            {
                "A": "Val_A",
                "B": "${A};Val_B;",
            },
        )
        assert env.str("B") == "Val_A;Val_B;"

    def test_default_operators(self, env: environs.Env, set_env):
        set_env(
            {
                "SET_VAR": "value",
                "EMPTY_VAR": "",
                "UNSET_DASH": "${EXPAND_UNSET-fallback}",
                "UNSET_COLON_DASH": "${EXPAND_UNSET:-fallback}",
                "EMPTY_DASH": "${EMPTY_VAR-fallback}",
                "EMPTY_COLON_DASH": "${EMPTY_VAR:-fallback}",
                "SET_COLON_DASH": "${SET_VAR:-fallback}",
                "COLON_IN_WORD": "${EXPAND_UNSET:-http://localhost:8000}",
            },
        )
        assert env.str("UNSET_DASH") == "fallback"
        assert env.str("UNSET_COLON_DASH") == "fallback"
        # Without the colon, an empty value is kept
        assert env.str("EMPTY_DASH") == ""
        assert env.str("EMPTY_COLON_DASH") == "fallback"
        assert env.str("SET_COLON_DASH") == "value"
        assert env.str("COLON_IN_WORD") == "http://localhost:8000"

    def test_alternate_operators(self, env: environs.Env, set_env):
        set_env(
            {
                "SET_VAR": "value",
                "EMPTY_VAR": "",
                "UNSET_PLUS": "a${EXPAND_UNSET+alternate}b",
                "EMPTY_PLUS": "${EMPTY_VAR+alternate}",
                "EMPTY_COLON_PLUS": "a${EMPTY_VAR:+alternate}b",
                "SET_PLUS": "${SET_VAR+alternate}",
                "SET_COLON_PLUS": "${SET_VAR:+alternate}",
            },
        )
        assert env.str("UNSET_PLUS") == "ab"
        assert env.str("EMPTY_PLUS") == "alternate"
        assert env.str("EMPTY_COLON_PLUS") == "ab"
        assert env.str("SET_PLUS") == "alternate"
        assert env.str("SET_COLON_PLUS") == "alternate"

    def test_assign_operators(self, env: environs.Env, set_env):
        set_env(
            {
                "SET_VAR": "value",
                "EMPTY_ASSIGN": "",
                "ASSIGN_UNSET": "${EXPAND_ASSIGNED=assigned}",
                "ASSIGN_EMPTY": "${EMPTY_ASSIGN:=filled}",
                "ASSIGN_SET": "${SET_VAR:=other}",
                "EMPTY_NO_COLON": "${EMPTY_NO_COLON_VAR=assigned}",
                "EMPTY_NO_COLON_VAR": "",
            },
        )
        assert env.str("ASSIGN_UNSET") == "assigned"
        # The assignment is visible to later lookups on this instance,
        # without mutating os.environ
        assert env.str("EXPAND_ASSIGNED") == "assigned"
        assert "EXPAND_ASSIGNED" not in os.environ
        assert env.str("ASSIGN_EMPTY") == "filled"
        assert env.str("EMPTY_ASSIGN") == "filled"
        assert env.str("ASSIGN_SET") == "value"
        assert env.str("EMPTY_NO_COLON") == ""

    def test_nested_expansions(self, env: environs.Env, set_env):
        set_env(
            {
                "INNER": "inner",
                "NESTED_DEFAULT": "${EXPAND_UNSET:-${INNER}}",
                "NESTED_FALLBACK": "${EXPAND_UNSET:-${ALSO_UNSET:-deep}}",
                "NESTED_ALTERNATE": "${INNER:+${INNER}-suffix}",
                "NESTED_IN_TEXT": "a ${EXPAND_UNSET:-${INNER}} b ${INNER}",
                "NESTED_ASSIGN": "${EXPAND_NESTED_ASSIGNED:=${INNER}}",
            },
        )
        assert env.str("NESTED_DEFAULT") == "inner"
        assert env.str("NESTED_FALLBACK") == "deep"
        assert env.str("NESTED_ALTERNATE") == "inner-suffix"
        assert env.str("NESTED_IN_TEXT") == "a inner b inner"
        assert env.str("NESTED_ASSIGN") == "inner"
        assert env.str("EXPAND_NESTED_ASSIGNED") == "inner"

    def test_nested_unset_still_errors(self, env: environs.Env, set_env):
        set_env({"BROKEN": "${EXPAND_UNSET:-${MISSING_INNER}}"})
        with pytest.raises(
            environs.EnvError,
            match=r'Environment variable "MISSING_INNER" not set',
        ):
            env.str("BROKEN")

    def test_unsupported_expansion_is_literal(self, env: environs.Env, set_env):
        set_env({"LITERAL": "${SET_VAR#prefix}", "SET_VAR": "value"})
        assert env.str("LITERAL") == "${SET_VAR#prefix}"


class TestFileAwareEnv:
    @pytest.fixture
    def fa_env(self):
        return environs.FileAwareEnv()

    @pytest.fixture
    def set_env_file(self, tmp_path, set_env):
        def _set_env_file(env_key, value, suffix="_FILE"):
            # create file with contents
            file = tmp_path / f"{env_key}_secret"
            file.write_text(value)
            # set env var with path to file
            file_env_key = f"{env_key}{suffix}"
            set_env(
                {
                    file_env_key: str(file),
                }
            )

        return _set_env_file

    @pytest.mark.parametrize(
        ("key", "value", "kwargs", "expected"),
        [
            ("KEY", "value from file", {}, "value from file"),
            (
                "DO_NOT_STRIP_WHITESPACE",
                " value from file with leading and trailing whitespaces \n",
                {},
                " value from file with leading and trailing whitespaces \n",
            ),
            (
                "STRIP_WHITESPACE",
                "\n  value from file with leading and trailing whitespaces \n",
                {"strip_whitespace": True},
                "value from file with leading and trailing whitespaces",
            ),
        ],
    )
    def test_read_from_file(
        self,
        set_env_file,
        key: str,
        value: str,
        kwargs: dict[str, typing.Any],
        expected: str,
    ):
        set_env_file(key, value)
        assert environs.FileAwareEnv(**kwargs).str(key) == expected

    def test_read_from_file_overrides_key(self, fa_env, set_env_file, set_env):
        set_env_file("KEY", "value from file")
        set_env(
            {
                "KEY": "value from env",
            }
        )
        assert fa_env.str("KEY") == "value from file"

    def test_read_from_non_existent_file(self, fa_env, set_env):
        """When an env var exists that points to a file, that file should exist."""
        set_env(
            {
                "KEY_FILE": "/path/to/non_existent/file",
            }
        )

        with pytest.raises(
            ValueError, match=r"The value of KEY_FILE must be a readable file path."
        ):
            fa_env.str("KEY")

    def test_read_from_file_path_is_not_a_file(self, fa_env, tmp_path, set_env):
        dir_path = tmp_path / "directory"
        dir_path.mkdir()
        set_env(
            {
                "KEY_FILE": str(dir_path),
            }
        )

        with pytest.raises(
            ValueError, match=r"The value of KEY_FILE must be a readable file path."
        ):
            fa_env.str("KEY")

    def test_read_from_file_path_is_unreadable(self, fa_env, tmp_path, set_env):
        file_path = tmp_path / "secret_file"
        file_path.write_text("value from file")
        file_path.chmod(0o000)
        set_env(
            {
                "KEY_FILE": str(file_path),
            }
        )

        with pytest.raises(
            ValueError, match=r"The value of KEY_FILE must be a readable file path."
        ):
            assert fa_env.str("KEY")

    def test_read_from_file_types(self, fa_env, set_env_file):
        set_env_file("KEY_BOOL", "true")
        set_env_file("KEY_INT", "123")
        set_env_file("KEY_FLOAT", "12.34")
        set_env_file("KEY_DECIMAL", "12.345")
        set_env_file("KEY_LIST", "foo,bar")
        set_env_file("KEY_TIMEDELTA", "123")
        # etc

        assert fa_env.bool("KEY_BOOL") is True
        assert fa_env.int("KEY_INT") == 123
        assert fa_env.float("KEY_FLOAT") == 12.34
        assert fa_env.decimal("KEY_DECIMAL") == Decimal("12.345")
        assert fa_env.list("KEY_LIST") == ["foo", "bar"]
        assert fa_env.timedelta("KEY_TIMEDELTA") == dt.timedelta(seconds=123)

    def test_request_suffixed_env_var(self, fa_env, set_env_file):
        """The env var with the _FILE suffix should be usable as a normal var."""
        set_env_file("KEY", "value from file")

        # use it as a path
        file_as_path = fa_env.path("KEY_FILE")
        assert file_as_path.exists()

        # use it as a string
        file_as_str = fa_env.str("KEY_FILE")
        assert str(file_as_path) == file_as_str

    def test_expand_value_from_file(self, set_env, set_env_file):
        fa_env = environs.FileAwareEnv(expand_vars=True)

        set_env({"DATABASE_URL": "postgres://user:${PASSWORD}@host:5432/dbname"})
        set_env_file("PASSWORD", "secret")

        assert fa_env.str("DATABASE_URL") == "postgres://user:secret@host:5432/dbname"

    def test_read_from_file_fall_back_to_default(self, fa_env, set_env_file):
        assert fa_env.str("KEY", default="default value") == "default value"

    def test_different_env_var_suffix(self, set_env_file):
        # create env var KEY_SECRETFILE pointing to a file
        set_env_file("KEY", "value from file", suffix="_SECRETFILE")

        default_fa_env = environs.FileAwareEnv()
        with pytest.raises(environs.EnvError):
            # using the default suffix will not work
            default_fa_env.str("KEY")

        custom_fa_env = environs.FileAwareEnv(file_suffix="_SECRETFILE")
        assert custom_fa_env.str("KEY") == "value from file"

    def test_read_from_file_via_read_env(self, tmp_path):
        secret_file = tmp_path / "secret.txt"
        secret_file.write_text("secret_value")
        env_file = tmp_path / ".env"
        env_file.write_text(f"MY_KEY_FILE={secret_file}\n")
        fa_env = environs.FileAwareEnv()
        fa_env.read_env(env_file)
        assert fa_env.str("MY_KEY") == "secret_value"
