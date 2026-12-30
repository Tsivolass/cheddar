"""Windows stops at 260 letters of a path unless it is written in a way of its own."""

from . import pc


def long(path):
    """The same path, in the form that every length of it can be opened with."""
    path = str(path)
    if not pc.WINDOWS or path.startswith("\\\\?\\"):
        return path
    return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path
