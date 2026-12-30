"""Logging utilities."""
from django.utils.log import AdminEmailHandler


class BriefAdminEmailHandler(AdminEmailHandler):
    """Email admins a short notice of an error.

    The default handler sends the traceback, cookies and settings. Those must
    not leave the server, and the traceback is already in the log.
    """

    def emit(self, record):
        """Send the email without the exception value or the query string.

        :param record: The logged error.
        :type record: logging.LogRecord
        """
        try:
            message = record.getMessage()
            lines = [message, '']
            request = getattr(record, 'request', None)
            if getattr(request, 'method', None):
                lines.append(f'Method: {request.method}')
            if getattr(record, 'status_code', None):
                lines.append(f'Status: {record.status_code}')
            if record.exc_info and record.exc_info[0]:
                lines.append(f'Exception: {record.exc_info[0].__name__}')
            lines += [
                f'Logger: {record.name}',
                '',
                'See the server log for the traceback.',
            ]
            self.send_mail(
                self.format_subject(f'{record.levelname}: {message}'),
                '\n'.join(lines),
                fail_silently=True
            )
        except Exception:
            self.handleError(record)
