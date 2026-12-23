from __future__ import annotations

from rest_framework import status as drf_status
from rest_framework.exceptions import APIException


class KernelDispatchRefused(APIException):
    """A bare ``DispatchError`` the kernel route refuses with: ``400``, ``{"detail": ...}``."""

    status_code = drf_status.HTTP_400_BAD_REQUEST
    default_detail = "The request was refused."
    default_code = "invalid"
