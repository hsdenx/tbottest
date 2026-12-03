"""
Unit tests for tbottest/boardgeneric.py: lnx_set_ethdevices(),
lnx_root_on_nfs() and board_testdir().

boardgeneric.py cannot be imported here (its module body resolves a real
board environment), so the functions' current source is taken out of it
with conftest.load_definition and run against a fake board shell and a
fake board ini. lnx_set_ethdevice() comes from tbottest/tc/network.py,
see test_network.py.
"""

import configparser
import os

import pytest

from conftest import fake_cmd_get_version, load_definition, load_module

BOARDGENERIC_PATH = os.path.join(
    os.path.dirname(__file__), "..", "tbottest", "boardgeneric.py"
)

network = load_module(
    "tbottest_tc_network_for_boardgeneric",
    os.path.join(os.path.dirname(__file__), "..", "tbottest", "tc", "network.py"),
)

ETHCFG = {"ipaddr": "192.168.3.20", "netmask": "255.255.255.0"}


@pytest.fixture(autouse=True)
def fresh_netcmd_cache():
    network._NETCMD.clear()
    yield
    network._NETCMD.clear()


class FakeIni:
    def __init__(self, values):
        self.values = values

    def get_config(self, name, default):
        return self.values.get(name, default)


class FakeShell:
    """board shell that has the commands in `commands` (for command -v)"""

    name = "board"

    def __init__(self, commands):
        self.commands = commands
        self.calls = []

    cmd_get_version = fake_cmd_get_version

    def test(self, *args):
        self.calls.append(("test",) + args)
        return args[:2] == ("command", "-v") and args[2] in self.commands

    def exec0(self, *args):
        self.calls.append(("exec0",) + args)
        return ""


class Funcs:
    pass


def load_set_ethdevices(ini=None):
    mod = Funcs()
    for name in ("lnx_root_on_nfs", "lnx_set_ethdevices"):
        part = load_definition(
            f"tbottest_boardgeneric_{name}_only",
            BOARDGENERIC_PATH,
            name,
            extra_src="import tbot",
        )
        setattr(mod, name, getattr(part, name))
    # lnx_set_ethdevices() calls these by their global names
    mod.lnx_set_ethdevices.__globals__.update(
        lnx_root_on_nfs=mod.lnx_root_on_nfs,
        lnx_set_ethdevice=network.lnx_set_ethdevice,
        cfg=FakeIni(ini or {}),
    )
    return mod


MOUNTS_NFS = """rootfs / rootfs rw 0 0
192.168.3.1:/srv/nfs/BOARDNAME/nfs / nfs rw,relatime,vers=3 0 0
proc /proc proc rw,relatime 0 0
"""

MOUNTS_FLASH = """/dev/root / jffs2 rw,relatime 0 0
192.168.3.1:/srv/nfs/data /mnt nfs rw,relatime,vers=3 0 0
proc /proc proc rw,relatime 0 0
"""


class MountsShell(FakeShell):
    def __init__(self, commands, mounts):
        super().__init__(commands)
        self.mounts = mounts

    def exec0(self, *args):
        if args == ("cat", "/proc/mounts"):
            return self.mounts
        return super().exec0(*args)


class TestLnxSetEthdevices:
    def test_root_on_nfs_skips_the_setup(self):
        lnx = MountsShell({"ip"}, MOUNTS_NFS)
        load_set_ethdevices().lnx_set_ethdevices(lnx, {"eth0": ETHCFG})
        assert lnx.calls == []

    def test_root_on_flash_sets_up_every_device(self):
        lnx = MountsShell({"ip"}, MOUNTS_FLASH)
        load_set_ethdevices().lnx_set_ethdevices(lnx, {"eth0": ETHCFG, "eth1": ETHCFG})
        assert [c[1:] for c in lnx.calls if c[0] == "exec0"] == [
            ("ip", "link", "set", "eth0", "down"),
            ("ip", "-4", "addr", "flush", "dev", "eth0"),
            ("ip", "addr", "add", "192.168.3.20/24", "dev", "eth0"),
            ("ip", "link", "set", "eth0", "up"),
            ("ip", "link", "set", "eth1", "down"),
            ("ip", "-4", "addr", "flush", "dev", "eth1"),
            ("ip", "addr", "add", "192.168.3.20/24", "dev", "eth1"),
            ("ip", "link", "set", "eth1", "up"),
        ]

    def test_linux_netcmd_from_board_ini(self):
        lnx = MountsShell({"ip"}, MOUNTS_FLASH)
        mod = load_set_ethdevices({"linux_netcmd": "ifconfig"})
        mod.lnx_set_ethdevices(lnx, {"eth0": ETHCFG})
        assert [c[1:] for c in lnx.calls if c[0] == "exec0" and c[1] != "cat"] == [
            ("ifconfig", "eth0", "down", "192.168.3.20", "netmask", "255.255.255.0", "up"),
        ]

    def test_nfs4_root(self):
        mounts = MOUNTS_NFS.replace(" nfs ", " nfs4 ")
        lnx = MountsShell({"ip"}, mounts)
        assert load_set_ethdevices().lnx_root_on_nfs(lnx) is True


def load_board_testdir(values):
    mod = load_definition(
        "tbottest_boardgeneric_board_testdir_only",
        BOARDGENERIC_PATH,
        "board_testdir",
        extra_src="cfg = None",
    )
    mod.cfg = FakeIni(values)
    return mod


class TestBoardTestdir:
    def test_default(self):
        assert load_board_testdir({}).board_testdir() == "/run/tbot-testdata/tbottests"

    def test_from_board_ini(self):
        mod = load_board_testdir({"testdir": "/home/root/tbottests"})
        assert mod.board_testdir() == "/home/root/tbottests"


INITCONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "tbottest", "initconfig.py")


class BoardIni:
    """
    the board ini as IniConfig reads it, with the real init_get_config()
    and init_get_config_keys() of tbottest/initconfig.py, for board "BOARDNAME"
    """

    def __init__(self, sections):
        self.config_parser = configparser.RawConfigParser()
        self.config_parser.read_dict(sections)
        from conftest import load_initconfig_functions

        self.ini = load_initconfig_functions(boardname="BOARDNAME")

    def get_config(self, name, default):
        return self.ini.init_get_config(self.config_parser, name, default)

    def get_config_keys(self, prefix):
        return self.ini.init_get_config_keys(self.config_parser, prefix)


def load_ub_env():
    mod = Funcs()
    for name in ("ub_env_groups", "ub_env_check_groups", "ub_env_select"):
        part = load_definition(
            f"tbottest_boardgeneric_{name}_only",
            BOARDGENERIC_PATH,
            name,
            extra_src="import ast",
        )
        setattr(mod, name, getattr(part, name))
    # ub_env_select() calls ub_env_check_groups() by its global name
    mod.ub_env_select.__globals__["ub_env_check_groups"] = mod.ub_env_check_groups
    return mod


def env(*names):
    return str([{"name": n, "val": n.upper()} for n in names])


GROUPS = {
    "setip": [{"name": "ipaddr", "val": "1"}],
    "uimageboot": [{"name": "load_uimage", "val": "2"}],
    "nfsboot": [{"name": "net_nfs", "val": "3"}],
    "fitboot": [{"name": "net_fit", "val": "4"}],
}
DEPENDS = {
    "uimageboot": ["setip"],
    "nfsboot": ["setip", "uimageboot"],
    "fitboot": ["setip"],
}


class TestUbEnvGroups:
    def test_groups_from_tc_in_ini_order(self):
        ub = load_ub_env()
        cp = BoardIni(
            {
                "TC": {
                    "ub_env": env("console"),
                    "ub_env_setip": env("ipaddr"),
                    "ub_env_depends": "{}",
                    "ub_env_bootcmd": "{}",
                    "ub_env_fitboot": env("net_fit"),
                    "uboot_prompt": "=> ",
                }
            }
        )
        groups = ub.ub_env_groups(cp)
        assert list(groups) == ["setip", "fitboot"]
        assert groups["setip"] == [{"name": "ipaddr", "val": "IPADDR"}]

    def test_board_section_hides_tc(self):
        ub = load_ub_env()
        cp = BoardIni(
            {
                "TC_BOARDNAME": {"ub_env_setip": env("serverip")},
                "TC": {"ub_env_setip": env("ipaddr"), "ub_env_fitboot": env("net_fit")},
            }
        )
        groups = ub.ub_env_groups(cp)
        assert groups["setip"] == [{"name": "serverip", "val": "SERVERIP"}]
        assert "fitboot" in groups

    def test_no_groups(self):
        ub = load_ub_env()
        cp = BoardIni({"TC": {"ub_env": env("console")}})
        assert ub.ub_env_groups(cp) == {}


class TestUbEnvSelect:
    def test_without_flag_all_groups_dependencies_first(self):
        ub = load_ub_env()
        order = ub.ub_env_select(GROUPS, DEPENDS, [])
        assert sorted(order) == sorted(GROUPS)
        assert order.index("setip") < order.index("uimageboot") < order.index("nfsboot")
        assert order.index("setip") < order.index("fitboot")

    def test_selection_adds_dependencies(self):
        ub = load_ub_env()
        assert ub.ub_env_select(GROUPS, DEPENDS, ["ub_env:fitboot"]) == ["setip", "fitboot"]

    def test_dependencies_over_two_levels(self):
        ub = load_ub_env()
        order = ub.ub_env_select(GROUPS, DEPENDS, ["ub_env:nfsboot"])
        assert order == ["setip", "uimageboot", "nfsboot"]

    def test_each_group_once_in_flag_order(self):
        ub = load_ub_env()
        order = ub.ub_env_select(GROUPS, DEPENDS, ["ub_env:fitboot,nfsboot"])
        assert order == ["setip", "fitboot", "uimageboot", "nfsboot"]

    def test_none(self):
        ub = load_ub_env()
        assert ub.ub_env_select(GROUPS, DEPENDS, ["ub_env:none"]) == []

    def test_unknown_group_in_flag(self):
        ub = load_ub_env()
        with pytest.raises(RuntimeError, match="ub_env:fitbot: unknown group"):
            ub.ub_env_select(GROUPS, DEPENDS, ["ub_env:fitbot"])

    def test_unknown_group_in_depends(self):
        ub = load_ub_env()
        with pytest.raises(RuntimeError, match="unknown group 'kernel'"):
            ub.ub_env_select(GROUPS, {"nfsboot": ["kernel"]}, [])

    def test_cycle(self):
        ub = load_ub_env()
        with pytest.raises(RuntimeError, match="cycle setip -> fitboot -> setip"):
            ub.ub_env_select(GROUPS, {"setip": ["fitboot"], "fitboot": ["setip"]}, ["ub_env:setip"])

    def test_no_groups_no_flag(self):
        ub = load_ub_env()
        assert ub.ub_env_select({}, {}, []) == []


BOOTCMDS = {"net_fit": ["fitboot"], "net_nfs": ["nfsboot"]}


class TestUbEnvBootcmd:
    def test_bootcmd_selects_its_groups(self):
        ub = load_ub_env()
        order = ub.ub_env_select(GROUPS, DEPENDS, ["bootcmd:net_fit"], BOOTCMDS)
        assert order == ["setip", "fitboot"]

    def test_bootcmd_with_dependencies(self):
        ub = load_ub_env()
        order = ub.ub_env_select(GROUPS, DEPENDS, ["bootcmd:net_nfs"], BOOTCMDS)
        assert order == ["setip", "uimageboot", "nfsboot"]

    def test_bootcmd_without_mapping_selects_all(self):
        ub = load_ub_env()
        order = ub.ub_env_select(GROUPS, DEPENDS, ["bootcmd:net_initramfs"], BOOTCMDS)
        assert sorted(order) == sorted(GROUPS)

    def test_bootcmd_with_empty_list_selects_none(self):
        ub = load_ub_env()
        bootcmds = dict(BOOTCMDS, boardenv=[])
        assert ub.ub_env_select(GROUPS, DEPENDS, ["bootcmd:boardenv"], bootcmds) == []

    def test_bootcmd_with_empty_list_and_ub_env_flag(self):
        ub = load_ub_env()
        bootcmds = dict(BOOTCMDS, boardenv=[])
        flags = ["ub_env:setip", "bootcmd:boardenv"]
        assert ub.ub_env_select(GROUPS, DEPENDS, flags, bootcmds) == ["setip"]

    def test_union_with_ub_env_flag(self):
        ub = load_ub_env()
        flags = ["ub_env:uimageboot", "bootcmd:net_fit"]
        assert ub.ub_env_select(GROUPS, DEPENDS, flags, BOOTCMDS) == [
            "setip",
            "uimageboot",
            "fitboot",
        ]

    def test_none_wins_over_bootcmd(self):
        ub = load_ub_env()
        flags = ["ub_env:none", "bootcmd:net_fit"]
        assert ub.ub_env_select(GROUPS, DEPENDS, flags, BOOTCMDS) == []

    def test_unknown_group_in_bootcmd(self):
        ub = load_ub_env()
        with pytest.raises(RuntimeError, match="ub_env_bootcmd: unknown group 'fit'"):
            ub.ub_env_select(GROUPS, DEPENDS, [], {"net_fit": ["fit"]})

    def test_bootcmd_key_is_no_group(self):
        ub = load_ub_env()
        cp = BoardIni({"TC": {"ub_env_bootcmd": str(BOOTCMDS)}})
        assert ub.ub_env_groups(cp) == {}


def _load_entry_flags_match():
    return load_definition(
        "tbottest_boardgeneric_entry_flags_match_only", BOARDGENERIC_PATH, "entry_flags_match"
    ).entry_flags_match


class TestUbEnvFlagSet:
    @pytest.fixture
    def flag_set(self):
        mod = load_definition(
            "tbottest_boardgeneric_ub_env_flag_set_only", BOARDGENERIC_PATH, "ub_env_flag_set"
        )
        mod.entry_flags_match = _load_entry_flags_match()
        return mod.ub_env_flag_set

    def test_without_flag_always(self, flag_set):
        assert flag_set({"name": "console", "val": "ttyCPM0"}, set())

    def test_with_flag(self, flag_set):
        ev = {"name": "console", "val": "silent", "flag": "silent"}
        assert flag_set(ev, {"silent"})
        assert not flag_set(ev, {"silentx", "nosilent"})
        assert not flag_set(ev, set())

    def test_value_flag(self, flag_set):
        ev = {"name": "x", "val": "1", "flag": "kasvariant"}
        assert flag_set(ev, {"kasvariant:glibc"})


class TestEntryFlagsMatch:
    @pytest.fixture
    def match(self):
        return _load_entry_flags_match()

    def test_flag_list_needs_all(self, match):
        entry = {"cmd": "x", "flag": ["gitlabci", "silent"]}
        assert match(entry, {"gitlabci", "silent"})
        assert not match(entry, {"gitlabci"})

    def test_noflag(self, match):
        entry = {"cmd": "lsusb -t", "noflag": ["bootcmd:rescue", "bootcmd:rescuetftp"]}
        assert match(entry, {"bootcmd:bootcmd"})
        assert not match(entry, {"bootcmd:rescuetftp"})
        # a value names exactly that value
        assert match(entry, {"bootcmd:rescueuuu"})

    def test_noflag_string_and_plain_name(self, match):
        entry = {"name": "date", "noflag": "gitlabci"}
        assert match(entry, set())
        assert not match(entry, {"gitlabci"})
        assert not match({"name": "x", "noflag": "bootcmd"}, {"bootcmd:tftp_nfs"})

    def test_flag_and_noflag(self, match):
        entry = {"name": "x", "flag": "gitlabci", "noflag": "bootcmd:rescue"}
        assert match(entry, {"gitlabci", "bootcmd:bootcmd"})
        assert not match(entry, {"gitlabci", "bootcmd:rescue"})
        assert not match(entry, {"bootcmd:bootcmd"})


class TestUbEnvEdit:
    @pytest.fixture
    def edit(self):
        return load_definition(
            "tbottest_boardgeneric_ub_env_edit_only", BOARDGENERIC_PATH, "ub_env_edit"
        ).ub_env_edit

    def test_append(self, edit):
        assert edit("quiet ", {"append": "initcall_debug"}) == "quiet initcall_debug"

    def test_append_to_unset(self, edit):
        assert edit("", {"append": "a b"}) == "a b"

    def test_append_once(self, edit):
        assert edit("a quiet", {"append": "quiet b"}) == "a quiet b"

    def test_remove_whole_words(self, edit):
        assert edit("quiet quietly quiet x", {"remove": "quiet"}) == "quietly x"

    def test_remove_then_append(self, edit):
        assert edit("rauc.slot=A quiet", {"remove": "rauc.slot=A", "append": "rauc.slot=B"}) == (
            "quiet rauc.slot=B"
        )


class TestUbEnvPrintenvValue:
    @pytest.fixture
    def value(self):
        return load_definition(
            "tbottest_boardgeneric_ub_env_printenv_value_only",
            BOARDGENERIC_PATH,
            "ub_env_printenv_value",
        ).ub_env_printenv_value

    def test_set(self, value):
        assert value("optargs", 0, "optargs=quiet a=b\n") == "quiet a=b"

    def test_without_newline(self, value):
        assert value("optargs", 0, "optargs=quiet") == "quiet"

    def test_not_set(self, value):
        assert value("optargs", 1, '## Error: "optargs" not defined\n') == ""

    def test_not_set_without_retcode(self, value):
        assert value("optargs", 0, '## Error: "optargs" not defined\n') == ""

    def test_other_variable_with_same_prefix(self, value):
        assert value("opt", 0, "optargs=quiet\n") == ""


class FakeUBoot:
    def __init__(self, env):
        self.vars = dict(env)
        self.calls = []

    def exec(self, *args):
        self.calls.append(args)
        name = args[1]
        if name in self.vars:
            return 0, f"{name}={self.vars[name]}\n"
        return 1, f'## Error: "{name}" not defined\n'

    def exec0(self, *args):
        self.calls.append(args)
        assert args[0] == "setenv" and len(args) == 2
        self.vars.pop(args[1], None)
        return ""

    def env(self, name, value):
        self.calls.append(("env", name, value))
        self.vars[name] = value
        return value


class TestUbEnvApply:
    @pytest.fixture
    def apply(self):
        mod = load_definition(
            "tbottest_boardgeneric_ub_env_apply_only", BOARDGENERIC_PATH, "ub_env_apply"
        )
        for name in ("ub_env_edit", "ub_env_printenv_value"):
            setattr(mod, name, getattr(load_definition(f"tbottest_bg_{name}", BOARDGENERIC_PATH, name), name))
        return mod.ub_env_apply

    def test_val_sets(self, apply):
        ub = FakeUBoot({})
        apply(ub, {"name": "console", "val": "silent"})
        assert ub.calls == [("env", "console", "silent")]

    def test_append_reads_the_board_value(self, apply):
        ub = FakeUBoot({"optargs": "consoleblank=0 quiet "})
        apply(ub, {"name": "optargs", "append": "initcall_debug"})
        assert ub.calls == [
            ("printenv", "optargs"),
            ("env", "optargs", "consoleblank=0 quiet initcall_debug"),
        ]

    def test_two_appends_add_up(self, apply):
        ub = FakeUBoot({"optargs": "quiet"})
        apply(ub, {"name": "optargs", "append": "init=/lib/systemd/systemd-bootchart"})
        apply(ub, {"name": "optargs", "append": "initcall_debug"})
        assert ub.vars["optargs"] == "quiet init=/lib/systemd/systemd-bootchart initcall_debug"

    def test_append_to_unset_variable(self, apply):
        ub = FakeUBoot({})
        apply(ub, {"name": "miscargs", "append": "ignore_loglevel"})
        assert ub.vars == {"miscargs": "ignore_loglevel"}

    def test_empty_result_deletes(self, apply):
        ub = FakeUBoot({"optargs": "quiet"})
        apply(ub, {"name": "optargs", "remove": "quiet"})
        assert ub.calls[-1] == ("setenv", "optargs")
        assert "optargs" not in ub.vars

    @pytest.mark.parametrize(
        "ev",
        [
            {"name": "optargs"},
            {"name": "optargs", "val": "quiet", "append": "initcall_debug"},
            {"name": "optargs", "val": "quiet", "remove": "quiet"},
        ],
    )
    def test_val_or_edit(self, apply, ev):
        ub = FakeUBoot({})
        with pytest.raises(ValueError, match="needs either val or append/remove"):
            apply(ub, ev)
        assert ub.calls == []


class TestGenericBoardConfig:
    """
    the methods of GenericBoardConfig that read keys of the board
    configuration when a testcase runs
    """

    def _gbc(self, monkeypatch, sections):
        import types
        import sys

        board = BoardIni(sections)

        class FakeCfg:
            workdir = "/setup"

            def get_config(self, name, default):
                return board.ini.init_get_config(board.config_parser, name, default)

            def get_config_literal(self, name, default):
                return board.ini.init_get_config_literal(board.config_parser, name, default)

        fake = types.ModuleType("_gbc_fake")
        fake.cfg = FakeCfg()
        fake.ini = types.SimpleNamespace(generic_get_boardname=lambda: "BOARDNAME")
        monkeypatch.setitem(sys.modules, "_gbc_fake", fake)
        mod = load_definition(
            "tbottest_boardgeneric_GenericBoardConfig_only",
            BOARDGENERIC_PATH,
            "GenericBoardConfig",
            extra_src="import inspect\nimport os\nfrom _gbc_fake import cfg, ini",
        )
        return mod.GenericBoardConfig(), board

    def test_kas_config_new_dict_with_hosts(self, monkeypatch):
        gbc, _ = self._gbc(monkeypatch, {"TC": {"kas": "{'kasconfigfile': 'x.yml'}"}})
        a = gbc.kas_config("lab", "bh")
        assert a == {"kasconfigfile": "x.yml", "labhost": "lab", "buildhost": "bh"}
        b = gbc.kas_config("lab2", "bh2")
        assert a["labhost"] == "lab" and b["labhost"] == "lab2"

    def test_kas_config_from_testcase_section(self, monkeypatch):
        gbc, board = self._gbc(
            monkeypatch,
            {
                "TC_BOARDNAME.generic_kas_build": {"kas": "{'kasconfigfile': 'tc.yml'}"},
                "TC": {"kas": "{'kasconfigfile': 'x.yml'}"},
            },
        )
        with board.ini.init_testcase("generic_kas_build"):
            assert gbc.kas_config("lab", "bh")["kasconfigfile"] == "tc.yml"

    def test_kas_config_missing(self, monkeypatch):
        gbc, _ = self._gbc(monkeypatch, {"TC": {}})
        with pytest.raises(RuntimeError, match="key kas is missing"):
            gbc.kas_config("lab", "bh")

    def test_lnx_dump_files(self, monkeypatch):
        gbc, _ = self._gbc(
            monkeypatch,
            {
                "TC": {
                    "lnx_dump_files": "[{'revfile': 'pinmux.reg', 'difffile': 'None', "
                    "'timeout': '0.1'}]"
                }
            },
        )
        assert gbc.get_lnx_dump_files() == [
            {
                "revfile": "/setup/tbotconfig/BOARDNAME/files/dumpfiles/pinmux.reg",
                "difffile": None,
                "timeout": "0.1",
            }
        ]


class TestShellSettings:
    """linux_plain_prompt and linux_safe_init_prompt of the board configuration"""

    def _mixin(self, monkeypatch, sections):
        import sys
        import types

        board = BoardIni(sections)
        fake = types.ModuleType("_mixin_fake")
        fake.cfg = types.SimpleNamespace(
            get_config=lambda name, default: board.ini.init_get_config(
                board.config_parser, name, default
            )
        )
        monkeypatch.setitem(sys.modules, "_mixin_fake", fake)
        mod = load_definition(
            "tbottest_boardgeneric_mixin_only",
            BOARDGENERIC_PATH,
            "_WorkdirTmpdirMixin",
            extra_src="import typing\nfrom typing import TypeVar\n"
            "from tbot.machine import linux\n"
            "_Self = TypeVar('_Self')\nfrom _mixin_fake import cfg",
        )
        return mod._WorkdirTmpdirMixin

    def test_defaults(self, monkeypatch):
        mixin = self._mixin(monkeypatch, {"TC": {}})
        assert mixin.interactive_plain_prompt is False
        assert mixin.safe_init_prompt is True

    def test_from_board_configuration(self, monkeypatch):
        mixin = self._mixin(
            monkeypatch,
            {"TC": {"linux_plain_prompt": "True", "linux_safe_init_prompt": "False"}},
        )
        assert mixin.interactive_plain_prompt is True
        assert mixin.safe_init_prompt is False
