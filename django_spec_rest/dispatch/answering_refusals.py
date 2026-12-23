from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from django_service_specs.services.service_error import ServiceError
from django_service_specs.types.dispatch_error import DispatchError

from django_spec_rest.dispatch.answer_refusal import answer_refusal
from django_spec_rest.dispatch.refused_call import RefusedCall
from django_spec_rest.service_specs.translate_drf_refusals import TRANSLATED_FROM


@contextmanager
def answering_refusals(request: Any = None) -> Generator[RefusedCall]:
    """Re-raise a kernel refusal inside the block as the DRF exception the map answers it with."""
    call = RefusedCall(request)
    try:
        yield call
    except (DispatchError, ServiceError) as exc:
        answer = answer_refusal(exc, call)
        if answer is exc:
            raise
        if answer is getattr(exc, TRANSLATED_FROM, None):
            context = answer.__context__
            try:
                raise answer
            finally:
                answer.__context__ = context
        raise answer from exc
