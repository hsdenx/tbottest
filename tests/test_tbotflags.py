"""
Unit tests for tbottest/tbotflags.py with the flags as set, as list (the -f
arguments of the command line) and as dictionary.
"""

import sys

import pytest

import tbottest.tbotflags as tbotflags


@pytest.fixture(params=["set", "list", "dict"])
def flags(request):
    """kasvariant:glibc, a bare silent and a URL value, in each form"""
    if request.param == "set":
        return {"kasvariant:glibc", "silent", "url:http://host:8080/x"}
    if request.param == "list":
        return ["kasvariant:glibc", "silent", "url:http://host:8080/x"]
    return {"kasvariant": "glibc", "silent": True, "url": "http://host:8080/x"}


class TestRead:
    def test_value(self, flags):
        assert tbotflags.flag_value("kasvariant", flags) == "glibc"

    def test_value_keeps_colons(self, flags):
        assert tbotflags.flag_value("url", flags) == "http://host:8080/x"

    def test_bare_flag_has_no_value(self, flags):
        assert tbotflags.flag_value("silent", flags) is None
        assert tbotflags.flag_values("silent", flags) == []

    def test_missing(self, flags):
        assert tbotflags.flag_value("boardname", flags) is None
        assert not tbotflags.flag_given("boardname", flags)

    def test_name_must_match(self, flags):
        assert tbotflags.flag_value("kas", flags) is None
        assert not tbotflags.flag_given("kas", flags)
        assert not tbotflags.flag_given("variant", flags)

    def test_given(self, flags):
        assert tbotflags.flag_given("silent", flags)
        assert tbotflags.flag_given("kasvariant", flags)

    def test_dict_value_converted_to_str(self):
        assert tbotflags.flag_value("n", {"n": 3}) == "3"

    def test_dict_with_old_form_key(self):
        # -f kasvariant:glibc with a tbot that keeps the flags in a dictionary
        assert tbotflags.flag_value("kasvariant", {"kasvariant:glibc": True}) == "glibc"

    def test_all_values(self):
        assert sorted(tbotflags.flag_values("p", {"p:a", "p:b", "q:c"})) == ["a", "b"]


class TestChange:
    def test_set_and_clear(self, flags):
        if isinstance(flags, list):
            pytest.skip("the command line arguments are not changed")
        tbotflags.flag_set("nopoweroff", flags)
        assert "nopoweroff" in flags
        tbotflags.flag_clear("nopoweroff", flags)
        assert "nopoweroff" not in flags
        tbotflags.flag_clear("nopoweroff", flags)

    def test_clear_keeps_entries_with_value(self):
        flags = {"p", "p:a"}
        tbotflags.flag_clear("p", flags)
        assert flags == {"p:a"}


def test_default_is_tbot_flags():
    tbot = sys.modules["tbot"]
    tbot.flags = {"boardname:foo"}
    assert tbotflags.flag_value("boardname") == "foo"
    tbotflags.flag_set("nopoweroff")
    assert "nopoweroff" in tbot.flags
    tbotflags.flag_clear("nopoweroff")
    assert "nopoweroff" not in tbot.flags
