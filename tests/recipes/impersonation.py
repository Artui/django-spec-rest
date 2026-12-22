from __future__ import annotations

import logging
from typing import Any

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.urls import path
from django.views.decorators.http import require_POST
from django_service_specs import (
    Impersonating,
    PrincipalUnavailable,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
)
from rest_framework import serializers
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request

from django_spec_rest import ServiceCreateView, ServiceViewSet
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from tests.testapp.models import Author, Post

logger = logging.getLogger("impersonation")


# --8<-- [start:policy]
def may_impersonate(actor: Any, subject: Any) -> bool:
    return actor.is_active and actor.is_staff and not (subject.is_staff or subject.is_superuser)


# --8<-- [end:policy]


# --8<-- [start:session]
SESSION_KEY = "impersonated_user"


@require_POST
def start(request: HttpRequest, pk: int) -> HttpResponse:
    subject = get_user_model().objects.filter(pk=pk).first()
    if subject is None or not may_impersonate(request.user, subject):
        raise PermissionDenied
    request.session[SESSION_KEY] = subject.pk
    return HttpResponse(status=204)


@require_POST
def stop(request: HttpRequest) -> HttpResponse:
    request.session.pop(SESSION_KEY, None)
    return HttpResponse(status=204)


# --8<-- [end:session]


# --8<-- [start:hook]
class ImpersonationMixin:
    authentication_classes = [SessionAuthentication]

    def get_principal(self, request: Request) -> Any:
        pk = getattr(request, "session", {}).get(SESSION_KEY)
        if pk is None:
            return request.user
        subject = get_user_model().objects.filter(pk=pk).first()
        if subject is None:
            raise PrincipalUnavailable("The person you were logged in as is gone.")
        return Impersonating(actor=request.user, subject=subject)


# --8<-- [end:hook]


class PostSerializer(serializers.ModelSerializer):
    class Meta:
        model = Post
        fields = ["title"]


SIGNED_IN = (DRFPermissionCheck([IsAuthenticated]),)


def my_posts(*, user: Any) -> Any:
    return Post.objects.filter(author__name=user.username)


# --8<-- [start:record]
def add_post(*, data: dict[str, Any], user: Any, impersonator: Any) -> Post:
    author = Author.objects.get(name=user.username)
    post = Post.objects.create(title=data["title"], author=author)
    logger.info("Post %s added for %s by %s", post.pk, user, impersonator or user)
    return post


# --8<-- [end:record]


class NewEmail(serializers.Serializer):
    email = serializers.EmailField()


# --8<-- [start:opt_out]
def change_email(*, user: Any, data: dict[str, Any]) -> None:
    user.email = data["email"]
    user.save(update_fields=["email"])


CHANGE_EMAIL = ServiceSpec(
    service=change_email,
    permissions=(DRFPermissionCheck([IsAuthenticated]),),
    validator=SerializerValidator(NewEmail),
    allow_impersonation=False,
)
# --8<-- [end:opt_out]


# --8<-- [start:routes]
class MyPosts(ImpersonationMixin, ServiceViewSet):
    action_specs = {
        "list": SelectorSpec(
            kind=SelectorKind.LIST,
            selector=my_posts,
            permissions=SIGNED_IN,
            presenter=SerializerPresenter(PostSerializer),
        ),
        "create": ServiceSpec(
            service=add_post,
            permissions=SIGNED_IN,
            validator=SerializerValidator(PostSerializer),
            presenter=SerializerPresenter(PostSerializer),
        ),
    }


class ChangeEmail(ImpersonationMixin, ServiceCreateView):
    spec = CHANGE_EMAIL


urlpatterns = [
    path("posts/", MyPosts.as_view({"get": "list", "post": "create"})),
    path("email/", ChangeEmail.as_view()),
    path("impersonate/<int:pk>/", start),
    path("impersonate/stop/", stop),
]
# --8<-- [end:routes]
