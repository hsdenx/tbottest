"""
Shared test infrastructure for pure-logic unit tests of tbottest.

Most tbottest modules have import-time side effects that require a
full tbot + board environment (tbotconfig/<board>/*.ini, tbot flags,
a real lab/board connection) -- see tbottest/initconfig.py, which
resolves and imports a board-specific module as soon as it is
imported. That makes it impossible to `import tbottest.xxx` directly
in a plain unit test.

To still unit-test the pure logic in these modules (string/config
parsing, retry loops, ...), this conftest installs lightweight
stand-ins for the tbot/tbot.machine modules into sys.modules, and
provides load_module() to import a single tbottest source file
directly from its path (bypassing tbottest/__init__.py and the
package import chain that would otherwise pull in a real board
environment).

These tests intentionally do NOT exercise anything that talks to
real hardware (lab hosts, boards, SSH/serial channels) -- that is
covered by tbot's own selftest suite and by running tbot testcases
against real hardware, not by this unit test suite.
"""

import argparse
import importlib.util
import os
import sys
import textwrap
import types

import pytest


class _PlaceholderMeta(type):
    """Lets attribute access chain arbitrarily deep on a _Placeholder
    (e.g. "linux.auth.Authenticator"), not just one level -- returns
    the same placeholder class again for any further attribute."""

    def __getattr__(cls, name):
        return cls

    def __class_getitem__(cls, item):
        return cls


class _AnyAttrModule(types.ModuleType):
    """
    A module stand-in that returns a harmless placeholder for any
    attribute access. Used for tbot submodules that are only ever
    referenced in type hints (e.g. "board.UBootShell") by code under
    test, or constructed as an inert sentinel value (e.g.
    "linux.RedirStdout(path)", "linux.Then") without inspecting it
    afterwards.
    """

    def __getattr__(self, name):
        # a fresh class per access, so e.g. "class Foo(linux.Bash,
        # linux.Builder)" doesn't collide on a shared placeholder
        class _Placeholder(metaclass=_PlaceholderMeta):
            def __init__(self, *args, **kwargs):
                pass

        return _Placeholder


class _ChainableNoop:
    """Stands in for tbot.log.c(...): supports arbitrary chained
    attribute access/color methods and is callable, always
    returning itself."""

    def __getattr__(self, name):
        return self

    def __call__(self, *args, **kwargs):
        return self


class _NoopCtxManager:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def install_tbot_stubs() -> None:
    """
    Install stand-ins for tbot/tbot.machine.* into sys.modules. Safe
    to call more than once (e.g. once per test module import).
    """
    tbot_mod = types.ModuleType("tbot")
    tbot_mod.flags = set()

    log_mod = types.ModuleType("tbot.log")
    log_mod.message = lambda *a, **kw: None
    log_mod.c = lambda *a, **kw: _ChainableNoop()
    tbot_mod.log = log_mod

    def testcase(f):
        return f

    tbot_mod.testcase = testcase
    tbot_mod.ctx = lambda: _NoopCtxManager()
    tbot_mod.role = types.SimpleNamespace(
        LocalHost=object(),
        LabHost=object(),
        BoardLinux=object(),
        BoardUBoot=object(),
        Board=object(),
    )
    tbot_mod.log_event = types.SimpleNamespace(
        command=lambda *a, **kw: _NoopCtxManager()
    )
    tbot_mod.selectable = types.SimpleNamespace(printed=False)

    def _build_parser():
        # minimal stand-in for tbot.newbot.build_parser(): only the
        # pieces initconfighelper.py actually reads (-f flags, testcase)
        p = argparse.ArgumentParser(prog="tbot", fromfile_prefix_chars="@")
        p.add_argument("-f", dest="flags", action="append", default=[])
        p.add_argument("testcase", nargs="*")
        return p

    newbot_mod = types.ModuleType("tbot.newbot")
    newbot_mod.build_parser = _build_parser
    tbot_mod.newbot = newbot_mod

    machine_mod = types.ModuleType("tbot.machine")
    linux_mod = _AnyAttrModule("tbot.machine.linux")

    class FakePath(str):
        # linux.Path(host, path) as in tbot, or FakePath(path)
        def __new__(cls, *args):
            return super().__new__(cls, args[-1])

        def __truediv__(self, other):
            return FakePath(f"{self}/{other}")

        def at_host(self, host):
            return str(self)

        def _local_str(self):
            return str(self)

    class LinuxShell:
        pass

    class Raw(str):
        pass

    class RedirStdout:
        """keeps its target, shows as >target in recorded commands"""

        def __init__(self, path):
            self.path = path

        def __str__(self):
            return f">{self.path}"

    class Workdir:
        @staticmethod
        def static(host, path):
            return FakePath(str(path))

    linux_mod.LinuxShell = LinuxShell
    linux_mod.Path = FakePath
    linux_mod.path = types.SimpleNamespace(Path=FakePath)
    linux_mod.Raw = Raw
    linux_mod.RedirStdout = RedirStdout
    linux_mod.Pipe = "|"
    linux_mod.Workdir = Workdir
    machine_mod.linux = linux_mod

    board_mod = _AnyAttrModule("tbot.machine.board")
    machine_mod.board = board_mod

    connector_mod = _AnyAttrModule("tbot.machine.connector")
    machine_mod.connector = connector_mod

    channel_mod = _AnyAttrModule("tbot.machine.channel")

    class DeathStringException(Exception):
        pass

    channel_mod.DeathStringException = DeathStringException
    machine_mod.channel = channel_mod

    class Optional:
        def __class_getitem__(cls, item):
            return cls

    ctx_mod = types.ModuleType("tbot.context")
    ctx_mod.Optional = Optional

    tc_mod = types.ModuleType("tbot.tc")
    tc_shell_mod = types.ModuleType("tbot.tc.shell")
    tc_shell_mod.copy = lambda *a, **kw: None

    for name, mod in [
        ("tbot", tbot_mod),
        ("tbot.log", log_mod),
        ("tbot.newbot", newbot_mod),
        ("tbot.machine", machine_mod),
        ("tbot.machine.linux", linux_mod),
        ("tbot.machine.board", board_mod),
        ("tbot.machine.connector", connector_mod),
        ("tbot.machine.channel", channel_mod),
        ("tbot.context", ctx_mod),
        ("tbot.tc", tc_mod),
        ("tbot.tc.shell", tc_shell_mod),
    ]:
        sys.modules[name] = mod


def install_real_submodule(dotted_name: str, path: str) -> None:
    """
    Load a real tbottest submodule (one with no heavy import-time
    side effects of its own, e.g. tbottest/common/utils.py) and
    register it in sys.modules under its real dotted name, so other
    modules under test that do e.g.
    "from tbottest.common.utils import string_to_dict" resolve it via
    the normal import system instead of failing with
    "No module named 'tbottest.common'; 'tbottest' is not a package".
    """
    parts = dotted_name.split(".")
    pkg = ""
    for part in parts[:-1]:
        pkg = f"{pkg}.{part}" if pkg else part
        sys.modules.setdefault(pkg, types.ModuleType(pkg))
    sys.modules[dotted_name] = load_module(dotted_name, path)


def install_fake_initconfig(boardname: str = "testboard") -> None:
    """
    Install a minimal fake tbottest.initconfig module, for testing
    modules (tc/common.py, common/boardlocking.py, ...) that only
    need generic_get_boardname() from it, without pulling in the
    real module's board-environment-resolving import-time side
    effects.
    """
    ini_mod = types.ModuleType("tbottest.initconfig")
    ini_mod.generic_get_boardname = lambda: boardname

    def copy_file(filename, newfile):
        with open(filename, "rt") as fin:
            data = fin.read()
        with open(newfile, "wt") as fout:
            fout.write(data)

    ini_mod.copy_file = copy_file
    sys.modules.setdefault("tbottest", types.ModuleType("tbottest"))
    sys.modules["tbottest.initconfig"] = ini_mod


def install_gpio_stub() -> None:
    """
    Install a lightweight stand-in for tbot_contrib.gpio.Gpio (used by
    powercontrol.GpiopmControl), since the real one talks to a live
    /sys/class/gpio via linux.LinuxShell exec/read/write calls.
    """
    gpio_mod = types.ModuleType("tbot_contrib.gpio")

    class FakeGpio:
        def __init__(self, host, gpio_number, *, sys_path=None):
            self.host = host
            self.gpio_number = gpio_number
            self.direction = None
            self.value = None

        def set_direction(self, direction):
            self.direction = direction

        def set_value(self, value):
            self.value = value

    gpio_mod.Gpio = FakeGpio
    sys.modules.setdefault("tbot_contrib", types.ModuleType("tbot_contrib"))
    sys.modules["tbot_contrib.gpio"] = gpio_mod


INITCONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "tbottest", "initconfig.py")

# the functions of tbottest/initconfig.py the methods of IniTBotConfig use
INITCONFIG_FUNCTIONS = (
    "init_testcase",
    "init_current_testcase",
    "init_config_sections",
    "init_get_config",
    "init_get_config_int",
    "init_get_config_literal",
    "init_get_config_keys",
    "init_section_get_config",
    "init_config_to_bool",
    "init_section_get_config_bool",
    "init_get_config_bool",
    "init_has_section",
    "init_find_sections",
    "init_lab_get_config",
    "init_read_inifile",
    "_closing_brace",
    "_flag_value",
    "init_config_substitute",
    "_resolve_expression",
    "_json_native",
    "init_json_value_to_str",
    "init_read_jsonfile",
    "init_read_configfile",
    "init_substitute_configparser",
    "init_config_to_json_dict",
)
INITBOTCONFIG_METHODS = (
    "get_section_config",
    "get_section_config_bool",
    "get_lab_config",
    "has_section",
    "find_sections",
)


def _source_with_decorators(src: str, node) -> str:
    """source of a top-level definition, with its decorators"""
    import ast

    decorators = getattr(node, "decorator_list", None)
    if not decorators:
        return ast.get_source_segment(src, node)
    lines = src.splitlines(keepends=True)
    return "".join(lines[decorators[0].lineno - 1 : node.end_lineno])


def load_initconfig_functions(boardname: str = "testboard", labsection: str = "LABHOST"):
    """
    The functions INITCONFIG_FUNCTIONS, the constant REQUIRED and the
    methods INITBOTCONFIG_METHODS of class IniTBotConfig, as they are in
    tbottest/initconfig.py, in one module. generic_get_boardname()
    returns boardname, the lab section is labsection.
    """
    import ast

    src = open(INITCONFIG_PATH).read()
    parts = [
        "import ast",
        "import configparser",
        "import contextlib",
        "import contextvars",
        "from configparser import ExtendedInterpolation",
        "import json",
        "import os",
        "import types",
        "import tbottest.tbotflags as tbotflags",
        f"def generic_get_boardname():\n    return {boardname!r}",
        f"inithelper = types.SimpleNamespace(get_lab_sectionname=lambda: {labsection!r}, "
        "get_tbot_flags=lambda: [])",
    ]
    methods = []
    for node in ast.parse(src).body:
        name = getattr(node, "name", None)
        if name in INITCONFIG_FUNCTIONS:
            parts.append(_source_with_decorators(src, node))
        elif isinstance(node, ast.Assign) and any(
            getattr(t, "id", None) in ("REQUIRED", "_CURRENT_TESTCASE") for t in node.targets
        ):
            parts.append(ast.get_source_segment(src, node))
        elif name == "IniTBotConfig":
            for item in node.body:
                if getattr(item, "name", None) in INITBOTCONFIG_METHODS:
                    methods.append(textwrap.dedent(ast.get_source_segment(src, item, padded=True)))
    mod = types.ModuleType("tbottest_initconfig_functions")
    exec(compile("\n\n".join(parts + methods), INITCONFIG_PATH, "exec"), mod.__dict__)
    return mod


class FakeIniTBotConfig:
    """
    IniTBotConfig over a configparser, with the methods of the real class
    (see load_initconfig_functions())
    """

    def __init__(self, config_parser, labsection: str = "LABHOST"):
        self.config_parser = config_parser
        funcs = load_initconfig_functions(labsection=labsection)
        for name in INITBOTCONFIG_METHODS:
            setattr(self, name, types.MethodType(getattr(funcs, name), self))


def install_fake_initbotconfig(sections: dict):
    """
    Install a fake tbottest.initconfig.IniTBotConfig backed by a real
    configparser.ConfigParser preloaded with `sections`
    ({section_name: {key: value}}), for modules (e.g. builders.py)
    that do `cfgt = ini.IniTBotConfig()` at import time and read
    it with its get_section_config() and friends. Returns the
    ConfigParser so tests can extend it further if needed.
    """
    import configparser

    cp = configparser.ConfigParser()
    for section, values in sections.items():
        cp[section] = values

    ini_mod = types.ModuleType("tbottest.initconfig")
    ini_mod.IniTBotConfig = lambda: FakeIniTBotConfig(cp)
    sys.modules.setdefault("tbottest", types.ModuleType("tbottest"))
    sys.modules["tbottest.initconfig"] = ini_mod
    return cp


class FakeCmdVersion:
    """stands in for tbot.machine.linux.CmdVersion in the fake shells"""

    def __init__(self, impl: str) -> None:
        self.impl = impl

    @property
    def found(self) -> bool:
        return self.impl != "notfound"

    @property
    def is_busybox(self) -> bool:
        return self.impl == "busybox"

    def __str__(self) -> str:
        return self.impl


def fake_cmd_get_version(shell, cmd: str, autoinstall: bool = False):
    """
    cmd_get_version() of tbot for a fake shell, as method of the fake
    class (cmd_get_version = fake_cmd_get_version). The command is
    there if shell.test("command", "-v", cmd) says so, and busybox if it
    is in shell.busybox.
    """
    if not shell.test("command", "-v", cmd):
        return FakeCmdVersion("notfound")
    if cmd in getattr(shell, "busybox", ()):
        return FakeCmdVersion("busybox")
    return FakeCmdVersion("full")


def load_module(name: str, path: str):
    """
    Import a single module directly from its file path, bypassing
    tbottest/__init__.py and any package-level import chain.
    """
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_definition(name: str, path: str, defname: str, extra_src: str = ""):
    """
    Extract a single top-level class/function definition (by source
    text, via ast) from `path` and exec it in a fresh module. Used
    for testing a self-contained piece (e.g. a metaclass) of a module
    whose *other* top-level code has import-time side effects that
    require a full board environment, without duplicating that piece
    into a separate, driftable copy: this always reflects whatever is
    currently in `path`.

    extra_src, if given, is executed before the extracted definition
    (e.g. to provide "import typing" if the definition needs it).
    """
    import ast

    src = open(path).read()
    tree = ast.parse(src)
    for node in tree.body:
        if getattr(node, "name", None) == defname:
            def_src = _source_with_decorators(src, node)
            break
    else:
        raise AssertionError(f"{defname!r} not found as a top-level definition in {path}")

    mod = types.ModuleType(name)
    # the definitions read the tbot flags with tbotflags
    extra_src = "import tbottest.tbotflags as tbotflags\n" + extra_src
    exec(compile(extra_src + "\n" + def_src, path, "exec"), mod.__dict__)
    return mod


install_tbot_stubs()

TBOTFLAGS_PATH = os.path.join(os.path.dirname(__file__), "..", "tbottest", "tbotflags.py")


def install_tbotflags() -> None:
    """
    Install the real tbottest/tbotflags.py as tbottest.tbotflags. It only
    needs tbot.flags, and the modules under test read the flags with it.
    """
    pkg = sys.modules.setdefault("tbottest", types.ModuleType("tbottest"))
    mod = load_module("tbottest.tbotflags", TBOTFLAGS_PATH)
    sys.modules["tbottest.tbotflags"] = mod
    pkg.tbotflags = mod


install_tbotflags()


@pytest.fixture(autouse=True)
def _reset_tbot_flags():
    """
    tbot.flags (from the stub installed above) is shared, mutable,
    process-global state -- reset it around every test so one test's
    flags can never leak into another.
    """
    tbot = sys.modules["tbot"]
    old = tbot.flags
    tbot.flags = set()
    yield
    tbot.flags = old
