"""Renaming a command group must propagate to nested command filters."""

from astrbot.core.star.command_management import _set_filter_fragment
from astrbot.core.star.filter.command import CommandFilter
from astrbot.core.star.filter.command_group import CommandGroupFilter


def test_group_rename_updates_child_command_names():
    group = CommandGroupFilter("old", alias={"o"})
    child = CommandFilter(
        "run",
        parent_command_names=list(group.get_complete_command_names()),
    )
    group.add_sub_command_filter(child)
    assert child.get_complete_command_names() == ["old run", "o run"]

    _set_filter_fragment(group, "new")
    assert child.parent_command_names == ["new", "o"]
    assert child.get_complete_command_names() == ["new run", "o run"]


def test_nested_group_rename_updates_deep_child():
    root = CommandGroupFilter("root")
    nested = CommandGroupFilter(
        "admin",
        parent_group=root,
    )
    root.add_sub_command_filter(nested)
    leaf = CommandFilter(
        "add",
        parent_command_names=list(nested.get_complete_command_names()),
    )
    nested.add_sub_command_filter(leaf)
    assert leaf.get_complete_command_names() == ["root admin add"]

    _set_filter_fragment(root, "app")
    assert leaf.get_complete_command_names() == ["app admin add"]
