import ast
import inspect
import time
import re
import tbot
from tbot.machine import board, linux, connector, channel
from typing import List, Tuple, TypeVar

import os

# import generic lab approach
from tbottest import labgeneric as lab
import tbottest.initconfig as ini
import tbottest.initconfighelper as inithelper
import tbottest.tbotflags as tbotflags
from tbottest.labgeneric import cfgt as cfglab
from tbottest.dynamicimport import get_boardmodule_import
from tbottest.dynamicimport import get_boardmodulepath_import
from tbottest.tc.network import lnx_set_ethdevice
from tbottest.tc.common import lnx_sudo
from tbottest.cmdversions import CmdVersionsMixin

# a JSON configuration does without boardspecific.py; flag dependent
# U-Boot variables go into ub_env with "flag", see ub_env_flag_set()
set_ub_board_specific = None
if not inithelper.config_is_json():
    try:
        set_ub_board_specific = getattr(get_boardmodule_import(), "set_ub_board_specific")
    except Exception:
        raise RuntimeError(
            "Please define at least a dummy set_ub_board_specific in "
            f"{get_boardmodulepath_import()}"
        )

cfg = ini.IniConfig()


class GenericBoardConfig:
    """
    configuration of the board for the generic testcases

    Holds what belongs to the board itself. The settings of a testcase are
    read with the get_config*() methods when the testcase runs, so a
    testcase decorated with :py:func:`tbottest.tc.generictestdef.tc_config`
    or :py:func:`tbottest.tc.generictestdef.require_cfg` finds its own
    section ``TC_BOARDNAME.TESTCASENAME`` first, see
    :py:func:`tbottest.initconfig.init_get_config`.
    """

    currentdir = os.path.dirname(os.path.abspath(inspect.getfile(inspect.currentframe())))
    workdir = os.path.dirname(currentdir)
    boardname = ini.generic_get_boardname()

    cfgp = cfg
    tmpdir = cfg.get_config("tmpdir", "/tmp")
    shelltype = cfg.get_config("shelltype", "ash")
    shelltype = shelltype.lower()

    def get_config(self, name: str, default: str):
        return cfg.get_config(name, default)

    def get_config_int(self, name: str, default: str):
        return cfg.get_config_int(name, default)

    def get_config_bool(self, name: str, default: bool) -> bool:
        return cfg.get_config_bool(name, default)

    def get_config_literal(self, name: str, default: str):
        return cfg.get_config_literal(name, default)

    def get_default_config(self, name: str, default: str):
        return cfg.get_default_config(name, default)

    def kas_config(self, lab, bh) -> dict:
        """
        returns the dictionary of key kas for :py:class:`tbottest.tc.kas.KAS`,
        a new one on every call, with lab host and build host filled in

        :param lab: lab host
        :param bh: build host
        """
        kas = self.get_config_literal("kas", "None")
        if not kas:
            raise RuntimeError("key kas is missing in the board configuration")
        kas["labhost"] = lab
        kas["buildhost"] = bh
        return kas

    def get_lnx_dump_files(self) -> list:
        """
        returns the list of key lnx_dump_files, revfile with the path of
        the dump files of the board, difffile and timeout "None" as None
        """
        dump_files = self.get_config_literal("lnx_dump_files", "[]")
        for entry in dump_files:
            entry[
                "revfile"
            ] = f"{cfg.workdir}/tbotconfig/{self.boardname}/files/dumpfiles/{entry['revfile']}"
            if entry["difffile"] == "None":
                entry["difffile"] = None
            if entry["timeout"] == "None":
                entry["timeout"] = None
        return dump_files


cfggeneric = GenericBoardConfig()

if cfggeneric.shelltype == "bash":
    BOARD_LINUX_SHELL = linux.Bash
else:
    BOARD_LINUX_SHELL = linux.Ash


class GenericUBoot(
    board.Connector, board.UBootAutobootInterceptSimple, board.UBootShell
):  # noqa: E501
    name = f"{ini.generic_get_boardname()}-uboot"
    cfgp = cfg
    prompt = cfgp.get_config("uboot_prompt", "=> ")
    # remove ""
    prompt = prompt.strip('"')

    # If U-Boot is not up after 90 seconds, something is seriously wrong
    # we must use here 90 seconds as wdt timeout is 90 seconds.
    boot_timeout = cfgp.get_config_int("uboot_boot_timeout", "90")

    ap = cfgp.get_config(
        "uboot_autoboot_prompt",
        b"autoboot:\\s{0,5}\\d{0,3}\\s{0,3}.{0,80}",  # noqa: W605
    )
    if ap is None:
        autoboot_prompt = None
    else:
        autoboot_prompt = tbot.Re(ap, re.DOTALL)

    ap = cfgp.get_config("uboot_autoboot_timeout", "0.1")
    if ap is None:
        autoboot_timeout = 0.1
    else:
        autoboot_timeout = float(ap)

    ap = cfgp.get_config("uboot_autoboot_keys", "None")
    if ap is None:
        autoboot_keys = None
    elif ap == "SPACE":
        autoboot_keys = " "
    elif 'bytearray:' in ap:
        ap = ap.replace("bytearray:", "")
        autoboot_keys = bytearray.fromhex(ap)
    else:
        autoboot_keys = str(ap)

    ap = cfgp.get_config("uboot_autoboot_iter", "None")
    if ap is None:
        pass
    else:
        autoboot_iter = int(ap)

    # U-Boot built without the hush parser has no $?: "echo $?" prints "$?"
    # and tbot fails converting that to an int. uboot_has_retcode = False
    # in the board ini makes exec() skip that query and report 0 for every
    # command, so exec0() cannot detect a failing command on such a board.
    has_retcode = cfgp.get_config("uboot_has_retcode", "True") != "False"

    def exec(self, *args) -> Tuple[int, str]:
        if self.has_retcode:
            return super().exec(*args)

        cmd = self.escape(*args)
        with tbot.log_event.command(self.name, cmd) as ev:
            self._sendline_read_echo(self.ch, cmd)
            with self.ch.with_stream(ev, show_prompt=False):
                out = self.ch.read_until_prompt()
            ev.data["stdout"] = out

        return (0, out)

    def get_death_strings(self) -> List[str]:
        return ast.literal_eval(self.cfgp.get_config("uboot_death_strings", "[]"))

    def init(self) -> None:
        if "uboot_no_env_set" in tbot.flags:
            return

        if "set-ethconfig" in tbot.flags:
            try:
                intf = cfglab.ubcfg[ini.generic_get_boardname()]["ethintf"]
            except Exception:
                intf = "eth0"

            ethdev = cfglab.ethdevices[ini.generic_get_boardname()][intf]
            self.env("ipaddr", ethdev["ipaddr"])
            self.env("serverip", ethdev["serverip"])
            self.env("netmask", ethdev["netmask"])
            self.env("ethaddr", ethdev["ethaddr"])
            self.env("date", cfglab.date)

        if "ignore_loglevel" in tbot.flags:
            out = self.exec0("printenv", "miscargs").strip()
            out = out + " ignore_loglevel"
            self.env("miscargs", out)
        if "enterinitramfs" in tbot.flags:
            out = self.exec0("printenv", "miscargs").strip()
            out = out + " enterinitramfs"
            self.env("miscargs", out)

        if "nobootcon" in tbot.flags:
            self.env("console", "silent")

        # ub_env always, then the selected ub_env_<name> groups, each
        # after the groups it depends on
        envvalues = ast.literal_eval(self.cfgp.get_config("ub_env", "[]"))
        groups = ub_env_groups(self.cfgp)
        depends = ast.literal_eval(self.cfgp.get_config("ub_env_depends", "{}"))
        bootcmds = ast.literal_eval(self.cfgp.get_config("ub_env_bootcmd", "{}"))
        for name in ub_env_select(groups, depends, tbot.flags, bootcmds):
            envvalues = envvalues + groups[name]
        for ev in envvalues:
            if ub_env_flag_set(ev, tbot.flags):
                ub_env_apply(self, ev)

        if set_ub_board_specific:
            set_ub_board_specific(self)


def entry_flags_match(entry: dict, flags) -> bool:
    """
    True if the entry of ub_env or linux_init applies to this run

    "flag" names one flag or a list of them, all of which have to be
    given; "noflag" one or a list, none of which may be given. A name
    matches the flag with or without a value (silent, kasvariant:glibc),
    a name with a value only that value (bootcmd:rescue). An entry with
    neither always applies.

    :param entry: {"name": .., "val": .., "flag": .., "noflag": ..} or
        {"cmd": .., "flag": .., "noflag": ..}
    :param flags: the tbot flags
    """

    def names(key):
        value = entry.get(key)
        if value is None:
            return []
        return [value] if isinstance(value, str) else list(value)

    if not all(tbotflags.flag_given(f, flags) for f in names("flag")):
        return False
    return not any(tbotflags.flag_given(f, flags) for f in names("noflag"))


def ub_env_flag_set(ev: dict, flags) -> bool:
    """
    True if the U-Boot variable ev of ub_env is to be set, see
    entry_flags_match()

    :param ev: entry of ub_env, {"name": .., "val": .., "flag": .., "noflag": ..}
    :param flags: the tbot flags
    """
    return entry_flags_match(ev, flags)


def ub_env_edit(value: str, ev: dict) -> str:
    """
    value of a U-Boot variable after the "remove" and "append" of the
    ub_env entry ev

    The value is taken as words separated by blanks. Every word of
    "remove" is taken out, then every word of "append" that is not in
    the value yet is added at the end. The words are joined with one
    blank.

    :param value: current value of the variable, "" if it is not set
    :param ev: entry of ub_env, {"name": .., "append": .., "remove": ..}
    :returns: the new value
    """
    remove = ev.get("remove", "").split()
    words = [w for w in value.split() if w not in remove]
    for w in ev.get("append", "").split():
        if w not in words:
            words.append(w)
    return " ".join(words)


def ub_env_printenv_value(name: str, retcode: int, out: str) -> str:
    """
    value of the U-Boot variable name from the output of printenv name,
    "" if the variable is not set

    A U-Boot without return codes (uboot_has_retcode = False) reports 0
    also for a variable that is not set, so the output must start with
    "<name>=".

    :param name: name of the variable
    :param retcode: return code of printenv
    :param out: output of printenv
    """
    if retcode != 0 or not out.startswith(name + "="):
        return ""
    value = out[len(name) + 1 :]
    return value[:-1] if value.endswith("\n") else value


def ub_env_apply(ub, ev: dict) -> None:
    """
    set the U-Boot variable of the ub_env entry ev

    An entry with "val" sets the variable to it. An entry with "append"
    or "remove" changes the current value of the variable on the board
    instead, see ub_env_edit(); a variable whose value is empty after
    that is deleted.

    :param ub: U-Boot shell of the board
    :param ev: entry of ub_env
    """
    edit = "append" in ev or "remove" in ev
    if edit == ("val" in ev):
        raise ValueError(
            f"ub_env entry {ev!r} needs either val or append/remove"
        )
    if not edit:
        ub.env(ev["name"], ev["val"])
        return

    retcode, out = ub.exec("printenv", ev["name"])
    value = ub_env_edit(ub_env_printenv_value(ev["name"], retcode, out), ev)
    if value:
        ub.env(ev["name"], value)
    else:
        ub.exec0("setenv", ev["name"])


def ub_env_groups(cfgp) -> dict:
    """
    the U-Boot environment groups ub_env_<name> of the board ini

    The keys come from get_config_keys(), the values from get_config(),
    like every other key, so a group in [TC_<boardname>] hides one of the
    same name in [TC]. The names are lower case, as configparser stores
    keys.

    :param cfgp: configuration of the board ini (IniConfig)
    :returns: dictionary group name -> list of {"name": .., "val": ..},
        in the order of the ini
    """
    groups = {}
    for key in cfgp.get_config_keys("ub_env_"):
        if key in ("ub_env_depends", "ub_env_bootcmd"):
            continue
        groups[key[len("ub_env_") :]] = ast.literal_eval(cfgp.get_config(key, "[]") or "[]")
    return groups


def ub_env_check_groups(groups: dict, mapping: dict, key: str) -> None:
    """
    stop with an error if mapping names a group that does not exist

    :param groups: the groups, see ub_env_groups()
    :param mapping: dictionary name -> list of group names; for
        ub_env_depends the keys are group names as well
    :param key: name of the ini key, for the error message
    """
    names = [n for deps in mapping.values() for n in deps]
    if key == "ub_env_depends":
        names = list(mapping) + names
    unknown = [n for n in names if n not in groups]
    if unknown:
        raise RuntimeError(f"{key}: unknown group {unknown[0]!r}, known are {sorted(groups)}")


def ub_env_select(groups: dict, depends: dict, flags, bootcmds: dict = None) -> list:
    """
    the ub_env_<name> groups to set, in the order to set them

    The tbot flag ub_env:<name>[,<name>...] selects groups, ub_env:none
    selects none. The flag bootcmd:<cmd> adds the groups bootcmds names
    for <cmd> (ub_env_bootcmd); a boot command named there with [] needs
    no group. Without ub_env and with a boot command ub_env_bootcmd does
    not name, or none, all groups are selected. The groups a selected group
    depends on (ub_env_depends) are added, and every group comes after
    the groups it depends on, each group once.

    :param groups: the groups, see ub_env_groups()
    :param depends: dictionary group name -> list of group names it
        depends on
    :param flags: the tbot flags
    :param bootcmds: dictionary boot command -> list of group names
    :returns: list of group names
    """
    bootcmds = bootcmds or {}
    ub_env_check_groups(groups, depends, "ub_env_depends")
    ub_env_check_groups(groups, bootcmds, "ub_env_bootcmd")

    flag = tbotflags.flag_value("ub_env", flags)
    bootcmd = tbotflags.flag_value("bootcmd", flags)
    bootgroups = list(bootcmds.get(bootcmd, []))
    if flag is None:
        # a boot command with [] needs no group, one not named all
        wanted = bootgroups if bootcmd in bootcmds else list(groups)
    else:
        wanted = [n.strip() for n in flag.split(",") if n.strip()]
        if wanted == ["none"]:
            return []
        wanted += bootgroups
    unknown = [n for n in wanted if n not in groups]
    if unknown:
        raise RuntimeError(f"ub_env:{unknown[0]}: unknown group, known are {sorted(groups)}")

    order = []

    def add(name, path):
        if name in order:
            return
        if name in path:
            raise RuntimeError(f"ub_env_depends: cycle {' -> '.join(path + [name])}")
        for dep in depends.get(name, []):
            add(dep, path + [name])
        order.append(name)

    for n in wanted:
        add(n, [])
    return order


def lnx_root_on_nfs(lnx) -> bool:
    """
    :param lnx: linux shell on the board
    :returns: True if the root filesystem of the board is mounted over NFS
    """
    for line in lnx.exec0("cat", "/proc/mounts").splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[1] == "/" and fields[2].startswith("nfs"):
            return True
    return False


def lnx_set_ethdevices(lnx, ethdevices: dict) -> None:
    """
    set up all ethernet devices of the board with lnx_set_ethdevice()

    Nothing is done when the root filesystem is mounted over NFS: the
    kernel has set up the interface for it already, and taking it down
    takes the root filesystem away from the board.

    :param lnx: linux shell on the board
    :param ethdevices: dictionary device name -> ethcfg, see
        lnx_set_ethdevice()
    """
    if lnx_root_on_nfs(lnx):
        tbot.log.message("root filesystem on NFS, ethernet setup skipped")
        return

    netcmd = cfg.get_config("linux_netcmd", "auto")
    for dev, ethcfg in ethdevices.items():
        lnx_set_ethdevice(lnx, dev, ethcfg, netcmd)


def add_death_strings(ch):
    dstr = ast.literal_eval(cfg.get_config("death_strings", "[]"))
    for m in dstr:
        ch.add_death_string(m)


_Self = TypeVar("_Self", bound="_WorkdirTmpdirMixin")


def board_testdir() -> str:
    """
    path of the board's testdir, without a connection to the board:
    testdir from the board ini, default /run/tbot-testdata/tbottests
    """
    return cfg.get_config("testdir", "/run/tbot-testdata/tbottests")


class _WorkdirTmpdirMixin:
    """
    Shared workdir/tmpdir for the Generic* board classes below: they
    all use the same fixed paths, regardless of which combination of
    board.Connector/board.LinuxBootLogin/etc. they otherwise inherit
    from.
    """

    # tbot's interactive_plain_prompt, for shells that print the colored
    # interactive prompt literally, like the ash of an old busybox.
    interactive_plain_prompt = cfg.get_config("linux_plain_prompt", "False") == "True"

    # tbot's safe_init_prompt, reads the prompt while tbot sets up the
    # shell with read_until_prompt_safe(), for consoles where kernel
    # messages tear the prompt apart
    safe_init_prompt = cfg.get_config("linux_safe_init_prompt", "True") == "True"

    @property
    def workdir(self: _Self) -> "linux.Path[_Self]":
        return linux.Workdir.static(self, "/run/tbot-testdata")

    def tmpdir(self: _Self) -> "linux.path.Path[_Self]":
        """
        returns tbot tmpdir for this lab
        """
        return linux.Workdir.static(self, "/tmp")

    @property
    def testdir(self: _Self) -> "linux.Path[_Self]":
        """
        directory for what testcases put on the board, key testdir
        in the board ini, default <workdir>/tbottests. It has to be in the
        root filesystem if testcases put files there through an NFS root.
        """
        return linux.Workdir.static(self, board_testdir())


class _BoardCmdVersions(CmdVersionsMixin):
    """
    preset for cmd_get_version() of the board, key cmd_versions in the
    board ini, see tbottest.cmdversions
    """

    cmd_versions_config = cfg.get_config("cmd_versions", "None")


class GenericLinuxBoot(
    _BoardCmdVersions,
    _WorkdirTmpdirMixin,
    board.LinuxUbootConnector,
    board.LinuxBootLogin,
    BOARD_LINUX_SHELL,
):
    name = f"{ini.generic_get_boardname()}-linux"

    uboot = GenericUBoot

    cfgp = cfg
    username = cfgp.get_config("linux_user", "root")
    password = cfgp.get_config("linux_password", "None")
    _login_prompt_cfg = cfgp.get_config("linux_login_prompt", "login: ")
    if _login_prompt_cfg == "login: ":
        # default: keep as plain literal string (unchanged behavior)
        login_prompt = _login_prompt_cfg
    else:
        # board-specific prompt: match as regex with optional trailing
        # whitespace, since configparser strips trailing whitespace from
        # ini values so a literal string can never end with the trailing
        # space/tab most shell prompts have.
        login_prompt = tbot.Re(re.escape(_login_prompt_cfg) + r"\s{0,4}$")

    login_delay = cfgp.get_config_int("linux_login_delay", "None")
    boot_timeout = cfgp.get_config_int("linux_boot_timeout", "None")

    def get_channel(self, ub: board.UBootShell) -> channel.Channel:
        """
        old bootcommands hardcoded... we should get rid of it
        only for backwardcompatibility
        """
        if "rescuetftp" in tbot.flags:
            ch = ub.boot("run", "rescuetftp")
        elif "rescue" in tbot.flags:
            ch = ub.boot("run", "rescue")
        elif "rescueuuu" in tbot.flags:
            with tbot.ctx() as cx:
                lab = cx.request(tbot.role.LabHost)
                up = lab.toolsdir()._local_str() + "/mfgtools/uuu/uuu"
                # root rights: sudo, unless the lab host is logged in as root
                up = " ".join(lnx_sudo(lab) + [up])
                bd = lab.tftp_dir()._local_str()
                # get U-Boot into fastboot mode
                cmd = cfggeneric.get_config("fb_cmd", "None")
                cmd = cmd.strip('"')
                ub.ch.sendline(cmd)
                # load images and boot
                cmd = f"{bd}/{cfggeneric.get_config('rescueimage', 'None')}"
                cmd = cmd.strip('"')
                lab.exec0(linux.Raw(f"{up} FB: download -f {cmd}"))
                cmd = f"{cfggeneric.get_config('fb_res_setup', 'None')}"
                cmd = cmd.strip('"')
                lab.exec0(linux.Raw(f"{up} FB: ucmd {cmd}"))
                cmd = f"{cfggeneric.get_config('fb_res_boot', 'None')}"
                cmd = cmd.strip('"')
                lab.exec0(linux.Raw(f"{up} FB: acmd {cmd}"))
            ch = ub.boot("")
        elif "tftpfit" in tbot.flags:
            ch = ub.boot("run", "tftp_mmc")
        elif "sdcard" in tbot.flags:
            ch = ub.boot("run", "boot_mmc")
        elif "emmc" in tbot.flags:
            ch = ub.boot("run", "boot_emmc")
        elif "kas" in tbot.flags:
            ch = ub.boot("run", "bootcmdkas")
        else:
            ch = ub.boot("run", "bootcmd")

        return ch

    def do_boot(self, ub: board.UBootShell) -> channel.Channel:
        ch = None
        for bootcmd in tbotflags.flag_values("bootcmd"):
            ch = ub.boot("run", bootcmd)

        if ch is None:
            ch = self.get_channel(ub)

        add_death_strings(ch)
        if "panic" in tbot.flags:
            # optional add deatch string
            self._dsc = ch.with_death_string("Kernel panic")
            self._dsc.__enter__()

        return ch

    def init(self) -> None:
        # Disable all clutter on the console
        self.exec("echo", "0 0 0 0", linux.Raw(">"), "/proc/sys/kernel/printk")
        if "linux_no_cmd_after_login" in tbot.flags:
            return
        if "noboardethinit" not in tbot.flags:
            lnx_set_ethdevices(self, cfglab.ethdevices[ini.generic_get_boardname()])

            lx_init_timeout = ast.literal_eval(self.cfgp.get_config("linux_init_timeout", "None"))
            if lx_init_timeout is not None:
                time.sleep(float(lx_init_timeout))

        lx_init = ast.literal_eval(self.cfgp.get_config("linux_init", "[]"))
        for cmd in lx_init:
            if not entry_flags_match(cmd, tbot.flags):
                continue
            try:
                mode = cmd["mode"]
            except Exception:
                mode = "exec0"

            if mode == "exec0":
                self.exec0(linux.Raw(cmd["cmd"]))
            else:
                self.exec(linux.Raw(cmd["cmd"]))


class GenericLinuxBootwithoutUBootwithoutLogin(
    _BoardCmdVersions, _WorkdirTmpdirMixin, board.Connector, BOARD_LINUX_SHELL
):
    """
    removed init function as we have an already running board, so we
    do not want to execute any init tasks.
    """

    name = f"{ini.generic_get_boardname()}-linux"

    cfgp = cfg
    username = cfgp.get_config("linux_user", "root")
    pwd = None


class GenericLinuxBootwithoutUBoot(
    _BoardCmdVersions,
    _WorkdirTmpdirMixin,
    board.Connector,
    board.LinuxBootLogin,
    BOARD_LINUX_SHELL,
):
    name = f"{ini.generic_get_boardname()}-linux"

    cfgp = cfg
    username = cfgp.get_config("linux_user", "root")
    password = cfgp.get_config("linux_password", "None")

    login_delay = cfgp.get_config_int("linux_login_delay", "None")
    boot_timeout = cfgp.get_config_int("linux_boot_timeout", "None")

    def init(self) -> None:
        add_death_strings(self.ch)
        # Disable all clutter on the console
        self.exec("echo", "0 0 0 0", linux.Raw(">"), "/proc/sys/kernel/printk")
        if "noboardethinit" in tbot.flags:
            return

        lnx_set_ethdevices(self, cfglab.ethdevices[ini.generic_get_boardname()])


class GenericLinuxAlwaysOn(
    _BoardCmdVersions, _WorkdirTmpdirMixin, board.Connector, BOARD_LINUX_SHELL
):
    name = f"{ini.generic_get_boardname()}-linux-on"

    cfgp = cfg

    def init(self) -> None:
        # Disable all clutter on the console
        # self.exec0("sysctl", "kernel.printk=1 1 1 1")
        pass


GenericLinux = GenericLinuxBoot
if "always-on" in tbot.flags:
    GenericBoard = lab.boardExtPower
    GenericLinux = GenericLinuxAlwaysOn  # noqa: F811 type: ignore
elif "do_power" in tbot.flags:
    GenericBoard = lab.boardControlFull
else:
    GenericBoard = lab.boardExtPower  # type: ignore

if "nouboot" in tbot.flags:
    if "ssh" in tbot.flags:
        GenericLinux = GenericLinuxBootwithoutUBootwithoutLogin
    else:
        GenericLinux = GenericLinuxBootwithoutUBoot


class GenericSSH(_BoardCmdVersions, _WorkdirTmpdirMixin, connector.SSHConnector, linux.Ash):
    hostname: str = None  # type: ignore
    username = "root"
    ignore_hostkey = True

    def __init__(self, lh: linux.Lab, lnx: linux.LinuxShell) -> None:
        # Find out IP address
        output = lnx.exec0("ip", "route", "get", "1")
        if "no-bootfit" not in tbot.flags:
            match = re.match(
                r"1.0.0.0 via \d+.\d+.\d+.\d+ dev \S+ src (?P<ipaddr>\d+.\d+.\d+.\d+)",  # noqa: E501
                output,
            )
        else:
            match = re.match(
                r"1.0.0.0 via \d+.\d+.\d+.\d+ dev \S+  src (?P<ipaddr>\d+.\d+.\d+.\d+)",  # noqa: E501
                output,
            )
        assert match is not None, f"invalid output from 'ip route' {output}"
        self.hostname = match.group("ipaddr")

        super().__init__(lh)


def register_machines(ctx):
    ctx.register(GenericBoard, tbot.role.Board)
    ctx.register(GenericUBoot, tbot.role.BoardUBoot)
    ctx.register(GenericLinux, tbot.role.BoardLinux)


FLAGS = {
    "do_power": "tbot controlls power on/off of the board",
    "always-on": "board is already on, log into linux",
    "rescue": "boot rescue mode",
    "rescuetftp": "boot rescue mode with rescue image from tftp",
    "rescueuuu": "load bootloader with uuu tool and boot into rescue image loaded with fastboot",
    "tftpfit": "load fitimage from tftp and boot with rootfs on ubi",
    "ignore_loglevel": "add ignore_loglevel to kernel cmdline (!! may break tbot !!)",
    "sdcard": "boot linux from sd card",
    "emmc": "boot linux from emmc",
    "panic": "add death string for kernel panic",
    "nouboot": "boot into linux without uboot interaction",
    "set-ethconfig": "set ethernet config in u-boot",
    "nobootcon": "silent bootlogs on console",
    "bootcmd": "run bootcommand command in U-Boot shell format: bootcmd:<command>",
    "useifconfig": "use oldstyle ifconfig instead of ip on every machine, overrides linux_netcmd",
    "enterinitramfs": "enter initramfs, add enterinitramfs to miscargs",
    "kas": 'U-Boot bootcmd "run bootcmdkas"',
    "linux_no_cmd_after_login": "set nothing after linux login (beside disable clutter)",
    "no-bootfit": 'with ssh, read the board IP from "ip route get 1" output with two spaces before src',
    "noboardethinit": "no ethernet setup of the board in linux after login",
    "uboot_no_env_set": "do not set any U-Boot environment after U-Boot login",
    "ub_env": "ub_env:<group>[,<group>...] sets ub_env and only these ub_env_<group> "
    "groups of the board ini (with the groups they depend on and those ub_env_bootcmd "
    "names for the flag bootcmd), ub_env:none none of them",
}
