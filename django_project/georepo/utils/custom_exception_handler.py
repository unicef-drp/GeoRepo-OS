from rest_framework.views import exception_handler
from rest_framework.response import Response
from rest_framework.exceptions import (
    NotAuthenticated,
    PermissionDenied as RestPermissionDenied,
    AuthenticationFailed
)
from django.core.exceptions import (
    ValidationError,
    PermissionDenied
)
from django.http import Http404
import logging
import traceback

from core.utils.errors import UNEXPECTED_ERROR_MESSAGE


logger = logging.getLogger(__name__)

EXCLUDED_EXCEPTIONS = (
    Http404,
    PermissionDenied,
    NotAuthenticated,
    RestPermissionDenied,
    AuthenticationFailed
)


def log_exception(exc):
    logger.error(f'Unexpected exception occured: {type(exc).__name__}')
    logger.error(exc)
    logger.error(traceback.format_exc())


def custom_exception_handler(exc, context):
    # Call REST framework's default exception handler first,
    # to get the standard error response.
    response = exception_handler(exc, context)

    if response is not None and response.status_code == 500:
        log_exception(exc)
        response.status_code = 400
        response.data = {'detail': UNEXPECTED_ERROR_MESSAGE}
    elif isinstance(exc, ValidationError):
        log_exception(exc)
        response = Response(
            {
                'detail': str(exc)
            },
            status=400,
            headers={}
        )
    elif response is None:
        log_exception(exc)
        # the message may contain SQL or other internals, keep it in the log
        response = Response(
            {
                'detail': UNEXPECTED_ERROR_MESSAGE
            },
            status=400,
            headers={}
        )
    elif not isinstance(exc, EXCLUDED_EXCEPTIONS):
        log_exception(exc)

    return response
