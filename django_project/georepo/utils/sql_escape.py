"""Escape user text that has to be written into a raw SQL string."""
import re

# any character that could end a quoted value, or that Tegola (${VAR}, !BBOX!)
# or str.format ({}) would replace inside the SQL
UNSAFE_CHARACTERS = re.compile(r'[^\w .()\-]')


def _unicode_escape(match: re.Match) -> str:
    code_point = ord(match.group())
    if code_point > 0xFFFF:
        return f'\\+{code_point:06X}'
    return f'\\{code_point:04X}'


def _quote(value: str, quote: str) -> str:
    escaped = UNSAFE_CHARACTERS.sub(_unicode_escape, value)
    prefix = '' if escaped == value else 'U&'
    return f'{prefix}{quote}{escaped}{quote}'


def quote_template_identifier(value: str) -> str:
    """Quote a name, e.g. a column alias, for SQL used as a template."""
    return _quote(value, '"')


def quote_template_literal(value: str) -> str:
    """Quote a string value for SQL used as a template."""
    return _quote(value, "'")


def quote_view_literal(value: str) -> str:
    """
    Quote a string value for the query of a dataset view.

    secure_view_query does not accept the U&'' form, so quotes are doubled.
    """
    return "'" + value.replace("'", "''") + "'"
