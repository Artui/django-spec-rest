from __future__ import annotations

import re
import sys
import tomllib
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

import django
from django.conf import settings
from django.core.management import call_command
from django.test import Client
from django.urls import path

# Filled once Django is set up; ``ROOT_URLCONF`` is this module.
urlpatterns: list[Any] = []


def _check_the_floors() -> None:
    """Exit unless every dependency is at its declared floor, where ``4.2`` means ``4.2.0``."""
    pyproject = Path(__file__).parents[1] / "pyproject.toml"
    above = []
    for entry in tomllib.loads(pyproject.read_text())["project"]["dependencies"]:
        found = re.match(r"([\w.-]+)(?:\[[^\]]*\])?>=([\d.]+)", entry)
        assert found, f"no floor to read in {entry!r}"
        name, floor = found.groups()
        installed = version(name)
        print(f"{name} {installed}, declared floor {floor}")
        if re.sub(r"(\.0)+$", "", installed) != re.sub(r"(\.0)+$", "", floor):
            above.append(name)
    if above:
        sys.exit(f"FAILED: not installed at the declared floor: {', '.join(above)}")


@dataclass
class _NewGroup:
    name: str


def _mount() -> None:
    # DRF reads settings as it is imported, so these wait for ``django.setup()``.
    from django.contrib.auth.models import Group  # noqa: PLC0415 - needs the app registry
    from django_service_specs import (  # noqa: PLC0415 - needs configured settings
        Parameter,
        Parameters,
        SelectorKind,
        SelectorSpec,
        ServiceSpec,
        Unrestricted,
    )
    from rest_framework import serializers  # noqa: PLC0415 - needs configured settings

    from django_spec_rest import (  # noqa: PLC0415 - needs configured settings
        SelectorRetrieveView,
        ServiceCreateView,
    )
    from django_spec_rest.service_specs.serializer_presenter import (  # noqa: PLC0415
        SerializerPresenter,
    )
    from django_spec_rest.service_specs.serializer_validator import (  # noqa: PLC0415
        SerializerValidator,
    )

    class GroupSerializer(serializers.Serializer):
        id = serializers.IntegerField()
        name = serializers.CharField()

    def create(*, data: _NewGroup) -> Group:
        return Group.objects.create(name=data.name)

    write = ServiceSpec(
        service=create,
        validator=SerializerValidator(_NewGroup),
        permissions=[Unrestricted()],
        presenter=SerializerPresenter(GroupSerializer),
    )
    read = SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=lambda *, pk: Group.objects.filter(pk=pk),
        reads=Parameters.of(Parameter("pk", "integer", required=True)),
        permissions=[Unrestricted()],
        presenter=SerializerPresenter(GroupSerializer),
    )
    urlpatterns.append(path("groups/", ServiceCreateView.as_view(spec=write)))
    urlpatterns.append(path("groups/<int:pk>/", SelectorRetrieveView.as_view(spec=read)))


def _serve() -> None:
    from django.contrib.auth.models import Group  # noqa: PLC0415 - needs the app registry

    call_command("migrate", verbosity=0)
    client = Client()

    created = client.post("/groups/", data={"name": "editors"}, content_type="application/json")
    assert created.status_code == 201, (created.status_code, created.content)
    group = Group.objects.get()
    assert created.json() == {"id": group.pk, "name": "editors"}, created.content
    print("SERVED a write:", created.status_code, created.json())

    read = client.get(f"/groups/{group.pk}/")
    assert read.status_code == 200, (read.status_code, read.content)
    assert read.json() == {"id": group.pk, "name": "editors"}, read.content
    print("SERVED a read:", read.status_code, read.json())

    refused = client.post("/groups/", data={"name": ""}, content_type="application/json")
    assert refused.status_code == 400, (refused.status_code, refused.content)
    assert list(refused.json()) == ["name"], refused.content
    assert Group.objects.count() == 1
    print("REFUSED a blank name:", refused.status_code, refused.json())


def main() -> None:
    _check_the_floors()
    settings.configure(
        SECRET_KEY="x",
        ALLOWED_HOSTS=["testserver"],
        USE_TZ=True,
        ROOT_URLCONF=__name__,
        INSTALLED_APPS=[
            "django.contrib.contenttypes",
            "django.contrib.auth",
            "rest_framework",
        ],
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
    )
    django.setup()
    _mount()
    _serve()


if __name__ == "__main__":
    main()
