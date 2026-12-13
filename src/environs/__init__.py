from __future__ import annotations

import collections
import contextlib
import functools
import inspect
import json as pyjson
import os
import re
import typing
from collections.abc import Mapping
from pathlib import Path

import marshmallow as ma
from dotenv.main import _walk_to_root, dotenv_values

from . import fields
from .exceptions import (
    EnvError,
    EnvNotSetError,
    EnvSealedError,
    EnvValidationError,
    ParserConflictError,
)

if typing.TYPE_CHECKING:
    import datetime as dt
    from decimal import Decimal
    from urllib.parse import ParseResult
    from uuid import UUID

    from .types import (
        DictFieldMethod,
        EnumFieldMethod,
        ErrorMapping,
        FieldFactory,
        FieldMethod,
        ListFieldMethod,
        ParserMethod,
        Subcast,
        TimeDeltaFieldMethod,
    )

    try:
        from dj_database_url import DBConfig
    except ImportError:
        pass

__all__ = [
    "Env",
    "EnvError",
    "EnvNotSetError",
    "EnvSealedError",
    "EnvValidationError",
    "FileAwareEnv",
    "ParserConflictError",
    "ValidationError",
    "env",
]

_T = typing.TypeVar("_T")
# Aliases for built-in types that are shadowed by Env class attributes
_StrType: typing.TypeAlias = str
_BoolType: typing.TypeAlias = bool
_IntType: typing.TypeAlias = int
_FloatType: typing.TypeAlias = float
_ListType: typing.TypeAlias = list
_DictType: typing.TypeAlias = dict

_EXPANSION_NAME_PATTERN = re.compile(r"[A-Za-z0-9_]+")
_EXPANSION_OPERATORS = (":-", ":+", ":=", "-", "+", "=")
_UNSET = object()


def _parse_expansions(
    value: str,
) -> list[tuple[int, int, str, str | None, str | None]]:
    """Find shell-style expansions in ``value``.

    Returns ``(start, end, name, operator, word)`` for each expansion.
    The word may itself contain expansions, so the closing brace is found
    by balancing nested ``${`` sequences rather than with a regex.
    Anything malformed or unsupported is left as literal text.
    """
    expansions = []
    index = 0
    while index < len(value):
        start = value.find("${", index)
        if start == -1:
            break
        if start > 0 and value[start - 1] == "\\":
            index = start + 2
            continue
        name_match = _EXPANSION_NAME_PATTERN.match(value, start + 2)
        if name_match is None:
            index = start + 2
            continue
        name = name_match.group()
        cursor = name_match.end()
        if cursor < len(value) and value[cursor] == "}":
            expansions.append((start, cursor + 1, name, None, None))
            index = cursor + 1
            continue
        operator = next(
            (op for op in _EXPANSION_OPERATORS if value.startswith(op, cursor)),
            None,
        )
        if operator is None:
            index = start + 2
            continue
        word_start = cursor + len(operator)
        depth = 0
        cursor = word_start
        end = None
        while cursor < len(value):
            if value.startswith("${", cursor) and value[cursor - 1] != "\\":
                depth += 1
                cursor += 2
            elif value[cursor] == "}":
                if depth == 0:
                    end = cursor
                    break
                depth -= 1
                cursor += 1
            else:
                cursor += 1
        if end is None:
            index = start + 2
            continue
        expansions.append((start, end + 1, name, operator, value[word_start:end]))
        index = end + 1
    return expansions


# Reexport marshmallow's validate module and ValidationError.
validate = ma.validate
# Custom validators should raise this for invalid input.
ValidationError = ma.ValidationError


def _field2method(
    field_or_factory: type[ma.fields.Field] | FieldFactory,
    method_name: str,
    *,
    preprocess: typing.Callable | None = None,
    preprocess_kwarg_names: typing.Sequence[str] = (),
) -> typing.Any:
    def method(
        self: Env,
        name: str,
        default: typing.Any = ...,
        subcast: Subcast[_T] | None = None,
        *,
        # Subset of relevant marshmallow.Field kwargs
        validate: (
            typing.Callable[[typing.Any], typing.Any]
            | typing.Iterable[typing.Callable[[typing.Any], typing.Any]]
            | None
        ) = None,
        # Additional kwargs are passed to Field constructor
        **kwargs,
    ) -> _T | None:
        if self._sealed:
            raise EnvSealedError(
                "Env has already been sealed. New values cannot be parsed.",
            )
        load_default = default if default is not Ellipsis else ma.missing
        preprocess_kwargs = {
            name: kwargs.pop(name) for name in preprocess_kwarg_names if name in kwargs
        }
        if isinstance(field_or_factory, type) and issubclass(
            field_or_factory,
            ma.fields.Field,
        ):
            field = field_or_factory(
                validate=validate,
                load_default=load_default,
                **kwargs,
            )
        else:
            parsed_subcast = _make_subcast_field(subcast) if subcast else ma.fields.Raw
            field = typing.cast("FieldFactory", field_or_factory)(
                subcast=parsed_subcast,
                validate=validate,
                load_default=load_default,
            )
        parsed_key, value, proxied_key = self._get_from_environ(name, default=Ellipsis)
        self._fields[parsed_key] = field
        source_key = proxied_key or parsed_key
        if value is Ellipsis:
            if default is not Ellipsis:
                self._values[parsed_key] = default
                return default
            if self.eager:
                raise EnvNotSetError(
                    f'Environment variable "{proxied_key or parsed_key}" not set',
                )
            self._errors[parsed_key].append("Environment variable not set.")
            return None
        try:
            if preprocess:
                value = preprocess(value, **preprocess_kwargs)
            value = field.deserialize(value)
        except ma.ValidationError as error:
            if self.eager:
                raise EnvValidationError(
                    f'Environment variable "{source_key}" invalid: {error.args[0]}',
                    error.messages,
                ) from error
            self._errors[parsed_key].extend(error.messages)
            return None
        else:
            self._values[parsed_key] = value
        return typing.cast("_T | None", value)

    method.__name__ = method_name
    return method


def _func2method(func: typing.Callable[..., _T], method_name: str) -> typing.Any:
    def method(
        self: Env,
        name: str,
        default: typing.Any = ...,
        **kwargs,
    ) -> _T | None:
        if self._sealed:
            raise EnvSealedError(
                "Env has already been sealed. New values cannot be parsed.",
            )
        parsed_key, raw_value, proxied_key = self._get_from_environ(name, default)
        self._fields[parsed_key] = ma.fields.Raw()
        source_key = proxied_key or parsed_key
        if raw_value is Ellipsis:
            if self.eager:
                raise EnvNotSetError(
                    f'Environment variable "{proxied_key or parsed_key}" not set',
                )
            self._errors[parsed_key].append("Environment variable not set.")
            return None
        try:
            value = func(raw_value, **kwargs)
        except (EnvError, ma.ValidationError) as error:
            messages = (
                error.messages
                if isinstance(error, ma.ValidationError)
                else [error.args[0]]
            )
            if self.eager:
                raise EnvValidationError(
                    f'Environment variable "{source_key}" invalid: {error.args[0]}',
                    messages,
                ) from error
            self._errors[parsed_key].extend(messages)
            return None
        else:
            self._values[parsed_key] = value
        return typing.cast("_T | None", value)

    method.__name__ = method_name
    return method


def _make_subcast_field(
    subcast: Subcast,
) -> type[ma.fields.Field]:
    if isinstance(subcast, type) and subcast in ma.Schema.TYPE_MAPPING:
        inner_field = ma.Schema.TYPE_MAPPING[subcast]
    elif isinstance(subcast, type) and issubclass(subcast, ma.fields.Field):
        inner_field = subcast
    elif callable(subcast):

        class SubcastField(ma.fields.Field):
            def _deserialize(self, value, *args, **kwargs):
                if not isinstance(value, str):
                    return value
                return subcast(value)  # type: ignore[operator]

        inner_field = SubcastField
    else:
        inner_field = ma.fields.Raw
    return inner_field


def _make_list_field(*, subcast: Subcast | None, **kwargs) -> ma.fields.List:
    inner_field = _make_subcast_field(subcast) if subcast else ma.fields.Raw
    return ma.fields.List(inner_field, **kwargs)


def _preprocess_list(
    value: str | typing.Iterable,
    *,
    delimiter: str = ",",
    **kwargs,
) -> typing.Iterable:
    if ma.utils.is_iterable_but_not_string(value) or value is None:
        return value
    return typing.cast("str", value).split(delimiter) if value != "" else []


def _preprocess_dict(
    value: str | typing.Mapping,
    *,
    subcast_keys: Subcast | None = None,
    subcast_values: Subcast | None = None,
    delimiter: str = ",",
    key_value_delimiter: str = "=",
    **kwargs,
) -> typing.Mapping:
    if isinstance(value, Mapping):
        return value
    subcast_keys_instance: ma.fields.Field
    if subcast_keys:
        subcast_keys_instance = _make_subcast_field(subcast_keys)(**kwargs)
    else:
        subcast_keys_instance = ma.fields.Raw()
    subcast_values_instance: ma.fields.Field
    if subcast_values:
        subcast_values_instance = _make_subcast_field(subcast_values)(**kwargs)
    else:
        subcast_values_instance = ma.fields.Raw()

    return {
        subcast_keys_instance.deserialize(
            key.strip(),
        ): subcast_values_instance.deserialize(val.strip())
        for key, val in (
            item.split(key_value_delimiter, 1) for item in value.split(delimiter) if value
        )
    }


def _preprocess_json(value: str | typing.Mapping | list, **kwargs) -> typing.Any:
    try:
        if isinstance(value, str):
            return pyjson.loads(value)
        if isinstance(value, (dict, list)) or value is None:
            return value
        raise ma.ValidationError("Not valid JSON.")
    except pyjson.JSONDecodeError as error:
        raise ma.ValidationError("Not valid JSON.") from error


def _dj_db_url_parser(value: str, **kwargs) -> DBConfig:
    try:
        import dj_database_url  # noqa: PLC0415
    except ImportError as error:
        raise RuntimeError(
            "The dj_db_url parser requires the dj-database-url package. "
            "You can install it with: pip install dj-database-url",
        ) from error
    try:
        return dj_database_url.parse(value, **kwargs)
    except Exception as error:
        raise ma.ValidationError("Not a valid database URL.") from error


def _dj_email_url_parser(value: str, **kwargs) -> dict:
    try:
        import dj_email_url  # noqa: PLC0415
    except ImportError as error:
        raise RuntimeError(
            "The dj_email_url parser requires the dj-email-url package. "
            "You can install it with: pip install dj-email-url",
        ) from error
    try:
        return dj_email_url.parse(value, **kwargs)
    except Exception as error:
        raise ma.ValidationError("Not a valid email URL.") from error


def _dj_cache_url_parser(value: str, **kwargs) -> dict:
    try:
        import django_cache_url  # noqa: PLC0415
    except ImportError as error:
        raise RuntimeError(
            "The dj_cache_url parser requires the django-cache-url package. "
            "You can install it with: pip install django-cache-url",
        ) from error
    try:
        return django_cache_url.parse(value, **kwargs)
    except Exception as error:
        # django_cache_url may raise Exception("Unknown backend...")
        #   so use that error message in the validation error
        raise ma.ValidationError(error.args[0]) from error


def _is_blank(value: typing.Any) -> _BoolType:
    return isinstance(value, str) and not value.strip()


class Env:
    """An environment variable reader."""

    __call__: FieldMethod[typing.Any] = _field2method(ma.fields.Raw, "__call__")

    int: FieldMethod[_IntType] = _field2method(ma.fields.Int, "int")
    bool: FieldMethod[_BoolType] = _field2method(ma.fields.Bool, "bool")
    str: FieldMethod[_StrType] = _field2method(ma.fields.Str, "str")
    float: FieldMethod[_FloatType] = _field2method(ma.fields.Float, "float")
    decimal: FieldMethod[Decimal] = _field2method(ma.fields.Decimal, "decimal")
    list: ListFieldMethod = _field2method(
        _make_list_field,
        "list",
        preprocess=_preprocess_list,
        preprocess_kwarg_names=("subcast", "delimiter"),
    )
    dict: DictFieldMethod = _field2method(
        ma.fields.Dict,
        "dict",
        preprocess=_preprocess_dict,
        preprocess_kwarg_names=(
            "subcast_keys",
            "subcast_key",
            "subcast_values",
            "delimiter",
            "key_value_delimiter",
        ),
    )
    json: FieldMethod[_ListType | _DictType] = _field2method(
        ma.fields.Raw,
        "json",
        preprocess=_preprocess_json,
    )
    datetime: FieldMethod[dt.datetime] = _field2method(ma.fields.DateTime, "datetime")
    date: FieldMethod[dt.date] = _field2method(ma.fields.Date, "date")
    time: FieldMethod[dt.time] = _field2method(ma.fields.Time, "time")
    timedelta: TimeDeltaFieldMethod = _field2method(fields.TimeDelta, "timedelta")
    path: FieldMethod[Path] = _field2method(fields.Path, "path")
    log_level: FieldMethod[_IntType] = _field2method(fields.LogLevel, "log_level")

    uuid: FieldMethod[UUID] = _field2method(ma.fields.UUID, "uuid")
    url: FieldMethod[ParseResult] = _field2method(fields.Url, "url")

    enum: EnumFieldMethod = _field2method(ma.fields.Enum, "enum")
    dj_db_url = _func2method(_dj_db_url_parser, "dj_db_url")
    dj_email_url = _func2method(_dj_email_url_parser, "dj_email_url")
    dj_cache_url = _func2method(_dj_cache_url_parser, "dj_cache_url")

    def __init__(
        self,
        *,
        eager: _BoolType = True,
        expand_vars: _BoolType = False,
        prefix: _StrType | None = None,
        ignore_empty: _BoolType = False,
    ):
        self.eager = eager
        self._sealed: bool = False
        self.expand_vars = expand_vars
        self.ignore_empty = ignore_empty
        self._fields: dict[_StrType, ma.fields.Field] = {}
        self._values: dict[_StrType, typing.Any] = {}
        self._errors: ErrorMapping = collections.defaultdict(list)
        self._prefix: _StrType | None = prefix
        self.__custom_parsers__: dict[_StrType, ParserMethod] = {}
        self._environ: dict[_StrType, _StrType] = {}
        # Values assigned by ${NAME=word} / ${NAME:=word} expansions.
        # Kept on the instance so os.environ is never mutated, and checked
        # first so an assignment is visible to later lookups.
        self._assigned_environ: dict[_StrType, _StrType] = {}

    def __repr__(self) -> _StrType:
        return f"<{self.__class__.__name__}(eager={self.eager}, expand_vars={self.expand_vars})>"

    def read_env(
        self,
        path: _StrType | Path | None = None,
        *,
        recurse: _BoolType = True,
        override: _BoolType = False,
        return_path: _BoolType = False,
    ) -> _BoolType | _StrType | None:
        """Read a .env file into this Env instance.

        If .env is not found in the directory from which this method is called,
        the default behavior is to recurse up the directory tree until a .env
        file is found. To disable this behavior, pass ``recurse=False``.

        Pass ``override=True`` to overwrite previously loaded values when
        loading multiple .env files.

        If ``return_path`` is ``True``, return the path to the loaded .env
        file (or ``None`` if no file was found) instead of a boolean.
        """
        env_path = None
        is_env_loaded = False
        if path is None:
            # By default, start search from the same directory this function is called
            current_frame = inspect.currentframe()
            if current_frame is None:
                raise RuntimeError("Could not get current call frame.")
            frame = current_frame.f_back
            assert frame is not None  # noqa: S101
            caller_dir = Path(frame.f_code.co_filename).parent.resolve()
            start = caller_dir / ".env"
        else:
            if Path(path).is_dir():
                raise ValueError("path must be a filename, not a directory.")
            start = Path(path)
        if recurse:
            start_dir, env_name = os.path.split(start)
            if not start_dir:  # Only a filename was given
                start_dir = os.getcwd()
            for dirname in _walk_to_root(start_dir):
                check_path = Path(dirname) / env_name
                if check_path.exists():
                    self._load_dotenv(check_path, override=override)
                    is_env_loaded = True
                    env_path = str(check_path)
                    break
        elif start.exists():
            self._load_dotenv(start, override=override)
            is_env_loaded = True
            env_path = str(start)

        if return_path:
            return env_path
        return is_env_loaded

    def _load_dotenv(
        self,
        path: _StrType | Path,
        *,
        override: _BoolType = False,
    ) -> None:
        """Load a .env file into self._environ."""
        values = dotenv_values(path)
        for key, value in values.items():
            if value is None:
                continue
            if override or key not in self._environ:
                self._environ[key] = value

    @contextlib.contextmanager
    def prefixed(self, prefix: _StrType) -> typing.Iterator[Env]:
        """Context manager for parsing envvars with a common prefix."""
        try:
            old_prefix = self._prefix
            if old_prefix is None:
                self._prefix = prefix
            else:
                self._prefix = f"{old_prefix}{prefix}"
            yield self
        finally:
            # explicitly reset the stored prefix on completion and exceptions
            self._prefix = None
        self._prefix = old_prefix

    def seal(self) -> None:
        """Validate parsed values and prevent new values from being added.

        :raises: environs.EnvValidationError
        """
        self._sealed = True
        if self._errors:
            error_messages = dict(self._errors)
            self._errors = {}
            raise EnvValidationError(
                f"Environment variables invalid: {error_messages}",
                error_messages,
            )

    def __getattr__(self, name: _StrType) -> typing.Any:
        try:
            return functools.partial(self.__custom_parsers__[name], self)
        except KeyError as error:
            raise AttributeError(f"{self} has no attribute {name}") from error

    def add_parser(self, name: _StrType, func: typing.Callable) -> None:
        """Register a new parser method with the name ``name``. ``func`` must
        receive the input value for an environment variable.
        """
        if hasattr(self, name):
            raise ParserConflictError(
                f"Env already has a method with name '{name}'. Use a different name.",
            )
        self.__custom_parsers__[name] = _func2method(func, method_name=name)

    def parser_for(
        self,
        name: _StrType,
    ) -> typing.Callable[[typing.Callable], typing.Callable]:
        """Decorator that registers a new parser method with the name ``name``.
        The decorated function must receive the input value for an environment variable.
        """

        def decorator(func: typing.Callable) -> typing.Callable:
            self.add_parser(name, func)
            return func

        return decorator

    def add_parser_from_field(
        self, name: _StrType, field_cls: type[ma.fields.Field]
    ) -> None:
        """Register a new parser method with name ``name``,
        given a marshmallow ``Field``.
        """
        self.__custom_parsers__[name] = _field2method(field_cls, method_name=name)

    def dump(self) -> typing.Mapping[_StrType, typing.Any]:
        """Dump parsed environment variables to a dictionary of simple data types
        (numbers and strings).
        """
        schema = ma.Schema.from_dict(self._fields)()
        return schema.dump(self._values)

    def _get_from_environ(
        self,
        key: _StrType,
        default: typing.Any,
        *,
        proxied: _BoolType = False,
    ) -> tuple[_StrType, typing.Any, _StrType | None]:
        """Access a value from os.environ. Handles proxied variables,
        e.g. SMTP_LOGIN={{MAILGUN_LOGIN}}.

        Returns a tuple (envvar_key, envvar_value, proxied_key). The ``envvar_key``
        will be different from the passed key for proxied variables. proxied_key
        will be None if the envvar isn't proxied.

        The ``proxied`` flag is recursively passed if a proxy lookup is required
        to get a proxy env key.
        """
        env_key, value, proxied_key = self._resolve_from_environ(
            key, default, proxied=proxied
        )
        if self.ignore_empty and not proxied and _is_blank(value):
            value = default
        return env_key, value, proxied_key

    def _resolve_from_environ(
        self,
        key: _StrType,
        default: typing.Any,
        *,
        proxied: _BoolType,
    ) -> tuple[_StrType, typing.Any, _StrType | None]:
        env_key = self._get_key(key, omit_prefix=proxied)
        raw_value = self._lookup_value(env_key)
        from_default = raw_value is _UNSET
        value = default if from_default else raw_value
        # a blank variable inside an expansion is kept unless it has a fallback
        if self.ignore_empty and proxied and default is not Ellipsis and _is_blank(value):
            value = default
        if self.expand_vars and hasattr(value, "strip"):
            expansions = _parse_expansions(value)
            if len(expansions) == 1 and expansions[0][:2] == (0, len(value)):
                # Full match expand_vars - special case keep default
                _, _, name, operator, word = expansions[0]
                expanded, source_key = self._evaluate_expansion(name, operator, word)
                if expanded is Ellipsis and default is not Ellipsis and not from_default:
                    expanded = default
                return key, expanded, source_key
            if expansions:  # Multiple or in text match expand_vars
                expanded, source_key = self._expand_string(value)
                return env_key, expanded, source_key
            # Remove escaped $
            value = value.replace(r"\$", "$")
        return env_key, value, None

    def _lookup_value(self, env_key: _StrType) -> typing.Any:
        if env_key in self._assigned_environ:
            return self._assigned_environ[env_key]
        return self._get_value(env_key, _UNSET)

    def _expand_string(self, value: _StrType) -> tuple[typing.Any, _StrType | None]:
        """Expand every expansion in ``value``.

        Returns ``(expanded, key)`` where key is the missing variable when
        the result is Ellipsis, otherwise the last variable expanded.
        """
        ret = ""
        prev_start = 0
        source_key = None
        for start, end, name, operator, word in _parse_expansions(value):
            expanded, source_key = self._evaluate_expansion(name, operator, word)
            if expanded is Ellipsis:
                return Ellipsis, source_key
            ret += value[prev_start:start].replace(r"\$", "$") + expanded
            prev_start = end
        ret += value[prev_start:].replace(r"\$", "$")
        return ret, source_key

    def _evaluate_expansion(
        self, name: _StrType, operator: _StrType | None, word: _StrType | None
    ) -> tuple[typing.Any, _StrType | None]:
        raw_value = self._lookup_value(name)
        is_unset = raw_value is _UNSET
        value = ""
        if not is_unset:
            value, source_key = self._expand_string(raw_value)
            if value is Ellipsis:
                return Ellipsis, source_key
        if operator is None:
            return (Ellipsis, name) if is_unset else (value, name)
        # The colon forms also trigger on an empty value. With ignore_empty,
        # a blank value counts as empty, as it did for :- fallbacks before.
        is_empty = not is_unset and (
            value == "" or (self.ignore_empty and _is_blank(value))
        )
        triggered = is_unset or (operator.startswith(":") and is_empty)
        if operator.endswith("+"):
            return ("", name) if triggered else self._expand_word(word, name)
        if not triggered:
            return value, name
        expanded, source_key = self._expand_word(word, name)
        if expanded is not Ellipsis and operator.endswith("="):
            self._assigned_environ[name] = expanded
        return expanded, source_key

    def _expand_word(
        self, word: _StrType | None, name: _StrType
    ) -> tuple[typing.Any, _StrType | None]:
        expanded, source_key = self._expand_string(word or "")
        return expanded, source_key or name

    def _get_key(self, key: _StrType, *, omit_prefix: _BoolType = False) -> _StrType:
        return self._prefix + key if self._prefix and not omit_prefix else key

    def _get_value(self, env_key: _StrType, default: typing.Any) -> typing.Any:
        try:
            return os.environ[env_key]
        except KeyError:
            return self._environ.get(env_key, default)


class FileAwareEnv(Env):
    """An environment variable reader that supports reading values from files."""

    def __init__(
        self,
        *,
        file_suffix: _StrType = "_FILE",
        eager: _BoolType = True,
        expand_vars: _BoolType = False,
        prefix: _StrType | None = None,
        strip_whitespace: _BoolType = False,
        ignore_empty: _BoolType = False,
    ):
        self.file_suffix: _StrType = file_suffix
        self.strip_whitespace: _BoolType = strip_whitespace
        super().__init__(
            eager=eager,
            expand_vars=expand_vars,
            prefix=prefix,
            ignore_empty=ignore_empty,
        )

    def _get_value(self, env_key: _StrType, default: typing.Any) -> typing.Any:
        """Return the contents of the file referenced in key <env_key>_FILE, if present."""
        file_key = f"{env_key}{self.file_suffix}"
        file_path = os.environ.get(file_key) or self._environ.get(file_key)
        if file_path and not (self.ignore_empty and _is_blank(file_path)):
            try:
                value: _StrType = Path(file_path).read_text()
                return value.strip() if self.strip_whitespace else value
            except (FileNotFoundError, IsADirectoryError, PermissionError) as err:
                raise ValueError(
                    f"The value of {file_key} must be a readable file path."
                ) from err
        return super()._get_value(env_key, default)


# Singleton instance, for convenience
env = Env()
