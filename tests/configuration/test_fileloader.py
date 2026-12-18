import json

import pytest

from pyaml import PyAMLException
from pyaml.configuration.fileloader import (
    FIELD_LOCATIONS_KEY,
    LOCATION_KEY,
    RESOLVERS,
    ROOT,
    LoadContext,
    RootFolder,
    load,
)


def test_rootfolder_uses_current_working_directory_when_no_path(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    root = RootFolder()

    assert root.get() == tmp_path.resolve()


def test_rootfolder_sets_explicit_path(tmp_path):
    root = RootFolder(tmp_path)

    assert root.get() == tmp_path.resolve()


def test_rootfolder_expands_relative_paths(tmp_path):
    root = RootFolder(tmp_path)

    assert root.expand_path("config.yaml") == (tmp_path / "config.yaml").resolve()


def test_rootfolder_expands_absolute_paths(tmp_path):
    root = RootFolder(tmp_path)
    absolute = (tmp_path / "nested" / "config.yaml").resolve()

    assert root.expand_path(absolute) == absolute


def test_rootfolder_set_updates_root(tmp_path):
    root = RootFolder(tmp_path)
    new_root = tmp_path / "other"

    before = root.expand_path("config.yaml")
    root.set(new_root)
    after = root.expand_path("config.yaml")

    assert root.get() == new_root.resolve()
    assert before == (tmp_path / "config.yaml").resolve()
    assert after == (new_root / "config.yaml").resolve()


def test_load_context_adds_and_removes_paths(tmp_path):
    ctx = LoadContext()
    path = tmp_path / "config.yaml"

    with ctx.loading(path):
        assert ctx.include_stack == [path]

    assert ctx.include_stack == []


def test_load_context_cleans_up_after_exception(tmp_path):
    ctx = LoadContext()
    path = tmp_path / "config.yaml"

    with pytest.raises(RuntimeError):
        with ctx.loading(path):
            raise RuntimeError

    assert ctx.include_stack == []


def test_load_yaml(tmp_path):
    ROOT.set(tmp_path)

    config = tmp_path / "config.yaml"
    config.write_text("a: 1\nb: hello\n")

    result = load("config.yaml")

    assert result["a"] == 1
    assert result["b"] == "hello"


def test_load_json(tmp_path):
    ROOT.set(tmp_path)

    config = tmp_path / "config.json"
    config.write_text(json.dumps({"a": 1, "b": "hello"}))

    result = load("config.json")

    assert result == {"a": 1, "b": "hello"}


def test_load_nested_yaml(tmp_path):
    ROOT.set(tmp_path)

    (tmp_path / "child.yaml").write_text("answer: 42\n")

    (tmp_path / "parent.yaml").write_text("child: $include(child.yaml)\n")

    result = load("parent.yaml")

    assert result["child"]["answer"] == 42


def test_load_nested_json(tmp_path):
    ROOT.set(tmp_path)

    (tmp_path / "child.json").write_text(json.dumps({"answer": 42}))

    (tmp_path / "parent.json").write_text(json.dumps({"child": "$include(child.json)"}))

    result = load("parent.json")

    assert result["child"]["answer"] == 42


@pytest.mark.parametrize("include_locations", [False, True])
@pytest.mark.parametrize(
    "expression",
    ["$include(subdir/child file.yaml)", "$include(  subdir/child file.yaml  )"],
)
@pytest.mark.parametrize("format", ["yaml", "json"])
def test_load_include_resolver_loads_nested_file(tmp_path, expression, format, include_locations):
    ROOT.set(tmp_path)

    (tmp_path / "subdir").mkdir()
    (tmp_path / "subdir" / "child file.yaml").write_text("answer: 42\n")
    content = f"target: {expression}\n" if format == "yaml" else json.dumps({"target": expression})
    (tmp_path / f"parent.{format}").write_text(content)

    result = load(f"parent.{format}", include_locations=include_locations)

    assert result["target"]["answer"] == 42
    assert (LOCATION_KEY in result["target"]) == include_locations


@pytest.mark.parametrize("expression", ["$env(TANGO_HOST)", "$env( TANGO_HOST )"])
def test_load_env_resolver_resolves_environment_variable(tmp_path, monkeypatch, expression):
    ROOT.set(tmp_path)

    monkeypatch.setenv("TANGO_HOST", "localhost:10000")
    (tmp_path / "config.yaml").write_text(f"host: {expression}\n")

    result = load("config.yaml")

    assert result["host"] == "localhost:10000"


def test_load_env_resolver_missing_variable_raises(tmp_path, monkeypatch):
    ROOT.set(tmp_path)

    monkeypatch.delenv("TANGO_HOST", raising=False)
    (tmp_path / "config.yaml").write_text("host: $env( TANGO_HOST )\n")

    with pytest.raises(PyAMLException, match="Environment variable 'TANGO_HOST' is not set"):
        load("config.yaml")


@pytest.mark.parametrize(
    "expression",
    ["http://$env(HOST):$env(PORT)", "http://$env(HOST):$env( PORT )"],
)
def test_interpolates_env_inside_string(tmp_path, monkeypatch, expression):
    ROOT.set(tmp_path)
    monkeypatch.setenv("HOST", "localhost")
    monkeypatch.setenv("PORT", "5432")

    (tmp_path / "config.yaml").write_text(f"url: {expression}\n")

    result = load("config.yaml")

    assert result["url"] == "http://localhost:5432"


def test_load_interpolates_env_multiple_times_in_one_string(tmp_path, monkeypatch):
    ROOT.set(tmp_path)

    monkeypatch.setenv("USER", "alice")

    (tmp_path / "config.yaml").write_text("message: hello $env(USER), $env(USER)!\n")

    result = load("config.yaml")

    assert result["message"] == "hello alice, alice!"


@pytest.mark.parametrize("expression", ["$path(subdir/missing.json)", "$path( subdir/missing.json )"])
def test_load_path_resolver_resolves_without_loading_file(tmp_path, expression):
    ROOT.set(tmp_path)

    (tmp_path / "config.yaml").write_text(f"target: {expression}\n")

    result = load("config.yaml")

    assert result["target"] == str((tmp_path / "subdir" / "missing.json").resolve())


def test_load_interpolated_include_resolver_inside_string_raises(tmp_path):
    ROOT.set(tmp_path)

    (tmp_path / "child.yaml").write_text("answer: 42\n")
    (tmp_path / "config.yaml").write_text('value: "prefix-$include( child.yaml )-suffix"\n')

    with pytest.raises(PyAMLException, match="cannot be interpolated into a string"):
        load("config.yaml")


def test_load_interpolation_unknown_resolver_raises(tmp_path):
    ROOT.set(tmp_path)

    (tmp_path / "config.yaml").write_text("value: prefix-$missing(VALUE)-suffix\n")

    with pytest.raises(PyAMLException, match="Unknown resolver 'missing'"):
        load("config.yaml")


@pytest.mark.parametrize("resolved", [42, False, None, {"answer": 42}, ["one", "two"]])
def test_custom_resolver_preserves_result_type(tmp_path, monkeypatch, resolved):
    ROOT.set(tmp_path)
    calls = []

    def custom(payload, context):
        calls.append((payload, context))
        return resolved

    monkeypatch.setitem(RESOLVERS, "custom_resolver", custom)
    (tmp_path / "config.json").write_text(json.dumps({"value": "$custom_resolver( argument:with:colons )"}))

    result = load("config.json")

    assert result["value"] is resolved
    assert len(calls) == 1
    assert calls[0][0] == "argument:with:colons"
    assert isinstance(calls[0][1], LoadContext)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("$echo()", ""),
        ("$echo( a(b)c )", "a(b)c"),
        ("$echo({name})", "{name}"),
        ("$echo($env(NOT_EVALUATED))", "$env(NOT_EVALUATED)"),
        ("prefix-$echo(one)$echo(two)-suffix", "prefix-onetwo-suffix"),
        ("$echo(a(b)c)-$echo(tail)", "a(b)c-tail"),
    ],
)
def test_function_resolver_payloads_and_interpolation(tmp_path, monkeypatch, expression, expected):
    ROOT.set(tmp_path)
    monkeypatch.setitem(RESOLVERS, "echo", lambda payload, context: payload)
    (tmp_path / "config.json").write_text(json.dumps({"value": expression}))

    assert load("config.json")["value"] == expected


@pytest.mark.parametrize(
    "expression",
    ["$path(data/run)1.mat)", "$path(data/run(1.mat)", "$include(missing.yaml))("],
)
def test_unmatched_resolver_parentheses_raise_before_resolution(tmp_path, expression):
    ROOT.set(tmp_path)
    (tmp_path / "config.yaml").write_text(f"value: {expression}\n")

    with pytest.raises(PyAMLException, match="Unmatched parentheses"):
        load("config.yaml")


@pytest.mark.parametrize("value", ["cost $5", "$env", "$5(HOST)", "plain (text)"])
def test_non_resolver_strings_are_preserved(tmp_path, value):
    ROOT.set(tmp_path)
    (tmp_path / "config.json").write_text(json.dumps({"value": value}))

    assert load("config.json")["value"] == value


@pytest.mark.parametrize("expression", ["$include(items.yaml)", "$include( items.yaml )"])
def test_load_list_include_extends_list(tmp_path, expression):
    ROOT.set(tmp_path)

    (tmp_path / "items.yaml").write_text("- one\n- two\n")

    (tmp_path / "parent.yaml").write_text(
        f"""
    values:
    - start
    - {expression}
    - [nested]
    - end
    """.strip()
    )

    result = load("parent.yaml")

    assert result["values"] == [
        "start",
        "one",
        "two",
        ["nested"],
        "end",
    ]


def test_load_yaml_omits_locations_by_default(tmp_path):
    ROOT.set(tmp_path)

    (tmp_path / "config.yaml").write_text("a: 1\n")

    result = load("config.yaml")

    assert LOCATION_KEY not in result
    assert FIELD_LOCATIONS_KEY not in result


def test_load_yaml_includes_locations_when_enables(tmp_path):
    ROOT.set(tmp_path)

    (tmp_path / "config.yaml").write_text("a: 1\n")

    result = load("config.yaml", include_locations=True)

    assert LOCATION_KEY in result
    assert FIELD_LOCATIONS_KEY in result


def test_load_invalid_yaml_raises_pyaml_exception(tmp_path):
    ROOT.set(tmp_path)

    (tmp_path / "bad.yaml").write_text("a:\n  - 1\n - 2\n")

    with pytest.raises(PyAMLException, match="bad.yaml"):
        load("bad.yaml")


def test_load_invalid_json_raises_pyaml_exception(tmp_path):
    ROOT.set(tmp_path)

    (tmp_path / "bad.json").write_text('{"a": }')

    with pytest.raises(PyAMLException, match="bad.json"):
        load("bad.json")


def test_load_circular_include_raises_pyaml_exception(tmp_path):
    ROOT.set(tmp_path)

    (tmp_path / "a.yaml").write_text("b: $include( b.yaml )\n")
    (tmp_path / "b.yaml").write_text("a: $include( a.yaml )\n")

    with pytest.raises(PyAMLException, match="Circular file inclusion"):
        load("a.yaml")


def test_load_function_include_preserves_missing_file_error(tmp_path):
    ROOT.set(tmp_path)
    (tmp_path / "config.yaml").write_text("child: $include( missing.yaml )\n")

    with pytest.raises(FileNotFoundError, match="missing.yaml"):
        load("config.yaml")
