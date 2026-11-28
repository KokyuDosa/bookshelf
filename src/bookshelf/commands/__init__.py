"""The bookshelf commands, one module per group. cli.py puts them together."""

from bookshelf.commands import add, checking, edit, find, importing, site, upkeep

# The order they appear in `bookshelf --help`.
GROUPS = (upkeep, importing, add, edit, checking, find, site)
