from __future__ import annotations

import logging

from django.db import OperationalError, ProgrammingError
from django.utils.deprecation import MiddlewareMixin

from .models import AccessLog

logger = logging.getLogger(__name__)


class APIAccessLogger(MiddlewareMixin):
    """
    Middleware that stores each API request in the AccessLog table.

    Required by the TP: keep track of who accessed which resource, when,
    along with the raw request information.
    """

    body_max_length = 4096

    def process_response(self, request, response):
        try:
            body = request.body.decode("utf-8", errors="replace")
            if len(body) > self.body_max_length:
                body = body[: self.body_max_length] + "...<truncated>"
        except OSError:
            body = ""

        try:
            query = {key: request.GET.getlist(key) for key in request.GET.keys()}
            AccessLog.objects.create(
                user=request.user if getattr(request, "user", None) and request.user.is_authenticated else None,
                method=request.method,
                path=request.path,
                query_params=query,
                body=body,
                status_code=getattr(response, "status_code", 0),
                remote_addr=request.META.get("REMOTE_ADDR"),
            )
        except (OperationalError, ProgrammingError):
            # Database might not be ready during migrations collectstatic etc.
            pass
        except Exception as exc:  # pragma: no cover - only logs unexpected errors
            logger.warning("Unable to log access: %s", exc)

        return response
