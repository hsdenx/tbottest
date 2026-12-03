"""
Read and change the tbot flags

tbot keeps the flags given with -f in tbot.flags, a set of strings. A flag
with a value is written <name>:<value> there, e.g. kasvariant:glibc. The
tbot pull request #121 (not merged) turns tbot.flags into a dictionary
name -> value, with True for a flag without a value. These functions work
with both forms, so the code that reads the flags does not depend on which
one the tbot in use has.

Every function takes the flags to look at as an optional argument, a set,
a list (the -f arguments of the command line, see
tbottest.initconfighelper.get_tbot_flags()) or a dictionary. Without it
they use tbot.flags.
"""

import typing

import tbot


def _flags(flags):
    return tbot.flags if flags is None else flags


def flag_values(name: str, flags=None) -> typing.List[str]:
    """
    all values of the flag name

    The values of the entries <name>:<value> and, in a dictionary, the
    value of the key name unless it is True (the flag without a value).
    The flag without a value gives no entry.

    :param name: name of the flag
    :param flags: the flags, default tbot.flags
    :returns: list of the values, empty if the flag has none
    """
    flags = _flags(flags)
    values = []
    if isinstance(flags, dict) and name in flags and flags[name] is not True:
        values.append(str(flags[name]))
    prefix = name + ":"
    for f in flags:
        if f.startswith(prefix):
            values.append(f[len(prefix) :])
    return values


def flag_value(name: str, flags=None) -> typing.Optional[str]:
    """
    value of the flag name

    As flag_values(), for a flag given once. If it is given more than once,
    one of the values; in a set which one is not defined.

    :param name: name of the flag
    :param flags: the flags, default tbot.flags
    :returns: the value, None if the flag has no value
    """
    values = flag_values(name, flags)
    return values[0] if values else None


def flag_given(name: str, flags=None) -> bool:
    """
    True if the flag name is given, with or without a value

    :param name: name of the flag
    :param flags: the flags, default tbot.flags
    """
    flags = _flags(flags)
    return name in flags or any(f.startswith(name + ":") for f in flags)


def flag_set(name: str, flags=None) -> None:
    """
    set the flag name without a value

    :param name: name of the flag
    :param flags: the flags, default tbot.flags
    """
    flags = _flags(flags)
    if isinstance(flags, dict):
        flags[name] = True
    else:
        flags.add(name)


def flag_clear(name: str, flags=None) -> None:
    """
    remove the flag name, if it is set

    In a dictionary the key name goes, with its value. Entries
    <name>:<value> stay.

    :param name: name of the flag
    :param flags: the flags, default tbot.flags
    """
    flags = _flags(flags)
    if isinstance(flags, dict):
        flags.pop(name, None)
    else:
        flags.discard(name)
