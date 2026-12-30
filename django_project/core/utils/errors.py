"""Error messages that are safe to show to users."""
from django.db import Error as DatabaseError

UNEXPECTED_ERROR_MESSAGE = (
    'An unexpected error occurred. Please contact the administrator.'
)


def get_public_error_message(exc):
    """Return the error message, without the details of database errors.

    Database errors contain parts of the SQL. Other messages are kept because
    they help users to fix their input, e.g. missing headers in a file.

    :param exc: The exception.
    :type exc: BaseException
    :return: Message that can be shown to the user.
    :rtype: str
    """
    # a database error can be wrapped in another one that repeats its message
    current, seen = exc, set()
    while current is not None and id(current) not in seen:
        # psycopg2 errors are not wrapped when raised outside of the ORM
        if (
            isinstance(current, DatabaseError) or
            type(current).__module__.startswith('psycopg2')
        ):
            return UNEXPECTED_ERROR_MESSAGE
        seen.add(id(current))
        current = current.__cause__
    return str(exc)
