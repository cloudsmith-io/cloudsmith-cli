# Copyright 2026 Cloudsmith Ltd
"""Tests for declaring nouns and verbs."""

import json
import sys
import types
from unittest.mock import patch

import click
import pytest
from click.testing import CliRunner

from cloudsmith_cli.cli import command, nouns


@pytest.fixture()
def widget():
    @click.group(cls=nouns.NounGroup)
    def widget_():
        pass

    return widget_


def option_names(cmd):
    return {opt for param in cmd.params for opt in param.opts}


def test_verb_outside_the_verb_set_is_rejected(widget):
    with pytest.raises(ValueError, match="`get` isn't a verb"):
        widget.verb("get")


def test_verb_adds_the_shared_and_api_options(widget):
    @widget.verb("list")
    @click.pass_context
    def list_widgets(ctx, opts):  # pylint: disable=unused-argument
        pass

    assert {"--config-file", "--output-format", "--api-key"} <= option_names(
        list_widgets
    )


def test_verb_without_the_api_leaves_out_the_api_options(widget):
    @widget.verb("view", api=False)
    @click.pass_context
    def view_widget(ctx, opts):  # pylint: disable=unused-argument
        pass

    names = option_names(view_widget)
    assert "--output-format" in names and "--api-key" not in names


def test_paginated_verb_adds_the_page_options(widget):
    seen = {}

    @widget.verb("list", api=False, paginated=True)
    @click.pass_context
    def list_widgets(ctx, opts, page, page_size, page_all):  # pylint: disable=unused-argument
        seen.update(page=page, page_size=page_size, page_all=page_all)

    result = CliRunner().invoke(widget, ["list", "--page", "2", "-l", "5"])

    assert result.exit_code == 0, result.output
    assert {"--page", "--page-size", "--page-all"} <= option_names(list_widgets)
    assert seen == {"page": 2, "page_size": 5, "page_all": False}


def test_verb_applies_extra_options_between_output_and_api(widget):
    order = []

    def marker(label):
        def option(f):
            def wrapper(*args, **kwargs):
                order.append(label)
                return f(*args, **kwargs)

            wrapper.__click_params__ = getattr(f, "__click_params__", [])
            return wrapper

        return option

    @widget.verb("list", api=False, options=[marker("first"), marker("second")])
    @click.pass_context
    def list_widgets(ctx, opts):  # pylint: disable=unused-argument
        order.append("command")

    result = CliRunner().invoke(widget, ["list", "-F", "json"])

    assert result.exit_code == 0, result.output
    assert order == ["first", "second", "command"]
    assert "--output-format" in option_names(list_widgets)


def test_verb_is_not_paginated_by_default(widget):
    @widget.verb("view", api=False)
    @click.pass_context
    def view_widget(ctx, opts):  # pylint: disable=unused-argument
        pass

    assert "--page" not in option_names(view_widget)


def test_verb_runs_with_its_options_and_aliases(widget):
    seen = {}

    @widget.verb("list", aliases=["ls"], api=False)
    @click.argument("name")
    @click.pass_context
    def list_widgets(ctx, opts, name):  # pylint: disable=unused-argument
        seen["name"] = name
        seen["output"] = opts.output

    result = CliRunner().invoke(widget, ["ls", "acme", "-F", "json"])

    assert result.exit_code == 0, result.output
    assert seen == {"name": "acme", "output": "json"}


def test_nested_noun_has_its_own_verbs(widget):
    part = widget.noun("part", aliases=["p"], help="Manage parts.")

    @part.verb("add", api=False)
    @click.pass_context
    def add_part(ctx, opts):  # pylint: disable=unused-argument
        click.echo("added")

    result = CliRunner().invoke(widget, ["p", "add"])

    assert isinstance(part, nouns.NounGroup)
    assert result.exit_code == 0, result.output
    assert result.stdout == "added\n"


def test_noun_imports_a_verbs_module_only_when_it_runs(monkeypatch, tmp_path):
    parent = command.AliasGroup()
    widget = nouns._add_noun(  # pylint: disable=protected-access
        parent,
        "widget",
        help="Manage widgets.",
        aliases=(),
        verbs={"view": "lazy_widget_view"},
        verb_aliases={"view": ["show"]},
    )
    # The verb's module imports its noun, as `package/download.py` does.
    monkeypatch.setitem(
        sys.modules, "lazy_widget_noun", types.SimpleNamespace(widget=widget)
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    (tmp_path / "lazy_widget_view.py").write_text(
        "import click\n"
        "from lazy_widget_noun import widget\n"
        "\n"
        "@widget.verb('view', aliases=['show'], api=False)\n"
        "@click.pass_context\n"
        "def view(ctx, opts):\n"
        "    click.echo('viewed')\n"
    )

    assert "lazy_widget_view" not in sys.modules
    result = CliRunner().invoke(parent, ["widget", "show"])

    assert result.exit_code == 0, result.output
    assert result.stdout == "viewed\n"
    assert "lazy_widget_view" in sys.modules
    monkeypatch.delitem(sys.modules, "lazy_widget_view")


def test_verbs_are_lowercase_words():
    assert all(verb.isalpha() and verb.islower() for verb in nouns.VERBS)


HOST = ["--api-host", "https://api.example.com"]


def invoke_tag_list(*args, env=None):
    """Run `package tag list` with the arguments given at each level."""
    from cloudsmith_cli.cli.commands.main import main

    with patch(
        "cloudsmith_cli.cli.commands.package.tag.api_get_package_tags",
        return_value=({"info": ["latest"]}, {}),
    ):
        return CliRunner().invoke(
            main, list(args), env=env, catch_exceptions=False, standalone_mode=False
        )


@pytest.mark.parametrize(
    "args",
    [
        ["package", "-k", "from-flag", "tag", "list", "a/b/c"],
        ["package", "tag", "-k", "from-flag", "list", "a/b/c"],
        ["package", "tag", "list", "a/b/c", "-k", "from-flag"],
    ],
    ids=["noun", "nested", "verb"],
)
def test_api_key_is_taken_at_every_level_and_resolved_once(args):
    from cloudsmith_cli.core.credentials.chain import CredentialProviderChain

    resolved = []
    resolve = CredentialProviderChain.resolve

    def record(self, context):
        resolved.append(context.api_key_from_flag)
        return resolve(self, context)

    with patch.object(CredentialProviderChain, "resolve", record):
        result = invoke_tag_list(*args, *HOST, env={"CLOUDSMITH_API_KEY": "from-env"})

    assert result.exit_code == 0, result.output
    assert resolved == ["from-flag"]


@pytest.mark.parametrize(
    "args",
    [
        ["package", "-F", "json", "tag", "list", "a/b/c"],
        ["package", "tag", "-F", "json", "list", "a/b/c"],
    ],
    ids=["noun", "nested"],
)
def test_output_format_of_a_noun_reaches_the_verb(args):
    result = invoke_tag_list(*args, *HOST, "-k", "key")

    assert result.exit_code == 0, result.output
    assert "data" in json.loads(result.stdout)


def test_noun_help_hides_the_shared_options_and_says_where_they_are():
    result = invoke_tag_list("package", "tag", "--help")

    assert "--api-key" not in result.stdout
    assert nouns.SHARED_OPTIONS_NOTE in result.stdout
    assert "--api-key" in invoke_tag_list("package", "tag", "list", "--help").stdout
