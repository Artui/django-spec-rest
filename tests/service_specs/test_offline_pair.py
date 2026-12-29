from __future__ import annotations

import asyncio
import gc
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.core.exceptions import ImproperlyConfigured
from django.test import RequestFactory
from django_service_specs import (
    ActingFor,
    ContextArguments,
    Impersonating,
    NotPermitted,
    Parameter,
    Parameters,
    PoolSeeds,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
    adispatch,
    build_call_context,
    check_call,
    dispatch,
)
from django_service_specs.authorization.permission_check import PermissionCheck
from django_service_specs.pool.seeded_pool import seeded_pool
from rest_framework.permissions import BasePermission
from rest_framework.request import Request

from django_spec_rest import offline_pair, offline_view
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from tests.impersonation import ALLOWED, people
from tests.testapp.models import Tag

_SEEN: list[tuple[str, Any, Any]] = []


def _club(*, request: Any) -> dict[str, Any]:
    return {} if request is None else {"club_pk": request.headers.get("X-Club")}


class StampsTheRequest(BasePermission):
    def has_permission(self, request: Any, view: Any) -> bool:
        _SEEN.append(("check", request, view))
        request.stamped = view.kwargs.get("club_pk")
        return True


def _stamp_read_off_the_view(request: Any, view: Any) -> str:
    _SEEN.append(("service", request, view))
    return f"{view.request.stamped} {view.action}"


SPEC = ServiceSpec(
    service=_stamp_read_off_the_view,
    atomic=False,
    permissions=(DRFPermissionCheck([StampsTheRequest]),),
)
OPEN_SPEC = ServiceSpec(
    service=lambda request, view: (request, view), atomic=False, permissions=(Unrestricted(),)
)
CHECKED_SPEC = ServiceSpec(
    service=lambda request, view: (request, view),
    atomic=False,
    permissions=(DRFPermissionCheck([StampsTheRequest]),),
)
PAIR = offline_pair(kwargs=_club)


@pytest.fixture(autouse=True)
def seen() -> Any:
    _SEEN.clear()
    yield
    _SEEN.clear()


def _context(club: str | None = "7", action: str = "club_name") -> dict[str, Any]:
    request = None if club is None else RequestFactory().get("/mcp/", HTTP_X_CLUB=club)
    return {"request": request, "view": None, "action": action}


def _mcp_seeds() -> PoolSeeds:
    return PoolSeeds().extend(**PAIR)


def _agents_seeds() -> PoolSeeds:
    own = {"request": lambda *, call_context: None, "view": lambda *, call_context: None}
    return PoolSeeds().extend(**{**own, **PAIR})


def _view_first() -> PoolSeeds:
    return PoolSeeds().extend(view=PAIR["view"], request=PAIR["request"])


SEEDS = pytest.mark.parametrize(
    "seeds", [_mcp_seeds(), _agents_seeds(), _view_first()], ids=["mcp", "agents", "view-first"]
)


@SEEDS
def test_what_a_permission_sets_on_the_request_is_read_off_the_view(seeds: PoolSeeds) -> None:
    context = _context()
    result = dispatch(
        SPEC, principal=User(username="u"), arguments={}, pool_seeds=seeds, call_context=context
    )
    assert result.value == "7 club_name"
    assert not hasattr(context["request"], "stamped")
    [(_, asked, asked_view), (_, request, view)] = _SEEN
    assert isinstance(request, Request)
    assert asked is request is view.request
    assert asked_view is view


class _NamesOnlyTheRequest(PermissionCheck):
    def has_permission(self, principal: Any, spec: Any, *, request: Any = None) -> bool:
        _SEEN.append(("check", request, None))
        return True


@pytest.mark.django_db
def test_every_pool_of_one_call_reads_one_pair_built_once() -> None:
    built = []
    seeds = PoolSeeds().extend(**offline_pair(kwargs=lambda: built.append(1) or {}))
    row = Tag.objects.create(name="a")

    def find(pk: int, request: Any) -> Any:
        request.found = pk
        return Tag.objects.filter(pk=pk)

    spec = ServiceSpec(
        service=lambda instance, view: (view.request.found, view.request),
        instance_selector_spec=SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=find,
            reads=Parameters.of(Parameter("pk", "integer", required=True)),
        ),
        permissions=[_NamesOnlyTheRequest()],
    )
    result = dispatch(
        spec,
        principal=User(username="u"),
        arguments={"pk": row.pk},
        pool_seeds=seeds,
        call_context=_context(),
    )
    assert result.value == (row.pk, _SEEN[0][1])
    assert built == [1]


def test_a_call_checked_then_run_reads_one_pair() -> None:
    user, context, seeds = User(username="u"), _context(), _mcp_seeds()
    call = check_call(SPEC, principal=user, arguments={}, pool_seeds=seeds, call_context=context)
    dispatch(
        SPEC,
        principal=user,
        arguments={},
        grant=call[1],
        seeds=call.seeds,
        pool_seeds=seeds,
        call_context=context,
    )
    [(_, asked, _), (_, request, view)] = _SEEN
    assert asked is request is view.request


def _run(context: dict[str, Any] | None, user: Any = None, seeds: PoolSeeds | None = None) -> Any:
    return dispatch(
        OPEN_SPEC,
        principal=User(username="u") if user is None else user,
        arguments={},
        pool_seeds=_mcp_seeds() if seeds is None else seeds,
        call_context=context,
    ).value


def _apart(first: Any, second: Any) -> bool:
    (request, view), (other, other_view) = first, second
    assert request is view.request
    assert other is other_view.request
    return request is not other and view is not other_view


def test_two_calls_one_after_the_other_share_no_pair() -> None:
    user, request = User(username="u"), RequestFactory().get("/")
    first = _run({"request": request}, user)
    assert _apart(first, _run({"request": request}, user))
    assert _apart(_run(None, user), _run(None, user))


def test_a_context_copied_from_a_call_s_own_is_another_call() -> None:
    user, context = User(username="u"), _context()
    outer = _run(context, user)
    assert _apart(outer, _run(build_call_context("test", base=context), user))
    copied, finished = {**context}, id(context)
    del context
    copies = [{**copied} for _ in range(1000)]
    assert finished not in {id(copy) for copy in copies}
    assert _apart(outer, _run(copies[0], user))


@pytest.mark.parametrize("half", ["user", "request"])
def test_a_context_holds_what_its_pair_was_built_for_so_no_id_is_reused(half: str) -> None:
    given = {"user": User(username="u"), "request": RequestFactory().get("/")}
    context: dict[str, Any] = {}
    built = PAIR["request"](**given, call_context=context)
    for served in (built, built._request):
        served.user = served.auser = None
    held = weakref.ref(given.pop(half))
    gc.collect()
    assert held() is not None


def test_two_builds_racing_on_one_context_answer_with_the_first() -> None:
    call: dict[str, Any] = {"user": User(username="u"), "call_context": {}}
    first: list[Any] = []

    def raced() -> dict[str, Any]:
        if not first:
            first.append(None)
            first[0] = pair["view"](**call)
        return {}

    pair = offline_pair(kwargs=raced)
    assert pair["view"](**call) is first[0]
    assert pair["request"](**call) is first[0].request


def test_a_call_that_resolved_one_half_leaves_nothing_for_the_next() -> None:
    user, request = User(username="u"), RequestFactory().get("/")
    half = PoolSeeds().extend(request=PAIR["request"])
    alone = seeded_pool(user=user, seeds=half, call_context={"request": request})["request"]
    after, view = _run({"request": request}, user)
    assert after is view.request
    assert after is not alone


def test_one_context_handed_to_another_person_action_or_request_builds_another_pair() -> None:
    user, context = User(username="u"), _context()
    first = _run(context, user)
    other = User(username="other")
    theirs = _run(context, other)
    assert _apart(first, theirs)
    assert (first[0].user, theirs[0].user) == (user, other)
    renamed = _run({**context, "action": "x"}, user)
    context["action"] = "renamed"
    assert _apart(first, _run(context, user))
    assert _run(context, user)[1].action == "renamed"
    assert renamed[1].action == "x"
    before = _run(context, user)
    context["request"] = RequestFactory().get("/", HTTP_X_CLUB="8")
    assert _apart(before, _run(context, user))
    assert _run(context, user)[1].kwargs == {"club_pk": "8"}


def test_two_helpers_on_one_context_keep_their_own_pairs() -> None:
    user, context = User(username="u"), _context()
    other = PoolSeeds().extend(**offline_pair(action="fixed"))
    assert _apart(_run(context, user), _run(context, user, other))
    assert _run(context, user, other)[1].action == "fixed"


def test_calls_in_threads_at_once_share_no_pair() -> None:
    user, request, together = User(username="u"), RequestFactory().get("/"), threading.Barrier(8)
    pair = offline_pair(kwargs=lambda: together.wait(10) and {} or {})
    seeds = PoolSeeds().extend(**pair)
    with ThreadPoolExecutor(8) as threads:
        runs = [threads.submit(_run, {"request": request}, user, seeds) for _ in range(8)]
        answers = [run.result() for run in runs]
    assert all(request is view.request for request, view in answers)
    assert len({id(request) for request, _ in answers}) == 8


def test_calls_on_one_loop_at_once_share_no_pair() -> None:
    user, request = User(username="u"), RequestFactory().get("/")
    waiting: list[Any] = []

    async def service(request: Any, view: Any) -> Any:
        waiting.append(view)
        while len(waiting) < 4:
            await asyncio.sleep(0)
        return request, view

    async def call() -> Any:
        spec = ServiceSpec(service=service, atomic=False, permissions=(Unrestricted(),))
        context = {"request": request}
        return await adispatch(
            spec, principal=user, arguments={}, pool_seeds=_mcp_seeds(), call_context=context
        )

    async def at_once() -> Any:
        return await asyncio.gather(*(call() for _ in range(4)))

    answers = [result.value for result in asyncio.run(at_once())]
    assert all(request is view.request for request, view in answers)
    assert len({id(request) for request, _ in answers}) == 4


def test_a_call_dispatched_inside_another_reads_its_own_pair() -> None:
    user, seeds = User(username="u"), _mcp_seeds()
    inner: list[Any] = []

    def outer(request: Any, view: Any, call_context: Any) -> Any:
        inner.append(_run(build_call_context("test", base=call_context, action="inner"), user))
        return request, view

    spec = ServiceSpec(service=outer, atomic=False, permissions=(Unrestricted(),))
    result = dispatch(
        spec, principal=user, arguments={}, pool_seeds=seeds, call_context=_context()
    ).value
    assert _apart(result, inner[0])
    assert (result[1].action, inner[0][1].action) == ("club_name", "inner")


def test_a_finished_call_s_pair_is_not_kept_alive() -> None:
    request, view = _run(_context())
    held = [weakref.ref(request), weakref.ref(view)]
    del request, view
    gc.collect()
    assert [ref() for ref in held] == [None, None]


def test_a_context_the_arguments_build_is_read_by_both() -> None:
    spec = ServiceSpec(
        service=lambda request, view: (request, view),
        atomic=False,
        permissions=[DRFPermissionCheck([StampsTheRequest])],
        context_arguments=ContextArguments(
            parameters=Parameters.of(Parameter("club", "string", required=True)),
            build=lambda arguments: {
                "request": RequestFactory().get("/", HTTP_X_CLUB=arguments["club"])
            },
        ),
    )
    request, view = dispatch(
        spec,
        principal=User(username="u"),
        arguments={"club": "9"},
        pool_seeds=_mcp_seeds(),
        call_context=_context(),
    ).value
    assert request is view.request is _SEEN[0][1]
    assert request.stamped == "9"


def test_route_reads_filled_on_a_copy_keep_the_request_shared() -> None:
    spec = ServiceSpec(
        service=lambda project_pk, request, view: (request, view),
        atomic=False,
        reads=Parameters.of(Parameter("project_pk", "integer", required=True)),
        permissions=[DRFPermissionCheck([StampsTheRequest], route_reads=["project_pk"])],
    )
    request, view = dispatch(
        spec,
        principal=User(username="u"),
        arguments={"project_pk": 3},
        pool_seeds=_mcp_seeds(),
        call_context=_context(),
    ).value
    _, asked, asked_view = _SEEN[0]
    assert asked_view.kwargs == {"club_pk": "7", "project_pk": 3}
    assert asked_view is not view
    assert asked is asked_view.request is request is view.request


@ALLOWED
@pytest.mark.django_db
def test_an_impersonation_s_subject_is_the_user_of_the_one_request() -> None:
    agent, customer = people()
    request, view = dispatch(
        CHECKED_SPEC,
        principal=Impersonating(agent, customer),
        arguments={},
        pool_seeds=_mcp_seeds(),
        call_context=_context(),
    ).value
    assert request is view.request is _SEEN[0][1]
    assert request.user == customer


def test_each_link_of_a_chain_is_asked_with_one_request_of_its_own() -> None:
    chain = ActingFor([User(username="person"), User(username="agent")])
    request, view = dispatch(
        CHECKED_SPEC,
        principal=chain,
        arguments={},
        pool_seeds=_mcp_seeds(),
        call_context=_context(),
    ).value
    assert request is view.request
    assert len(_SEEN) == 2
    for _, asked, asked_view in _SEEN:
        assert asked is asked_view.request
        assert asked is not request


def test_a_call_with_no_request_is_offered_an_offline_pair() -> None:
    user = AnonymousUser()
    request, view = _run(_context(None), user)
    assert request is view.request
    assert (request.user, view.kwargs) == (user, {})


def test_called_by_hand_with_no_context_each_resolver_builds_its_own() -> None:
    user = User(username="u")
    assert PAIR["request"](user=user).user is user
    assert PAIR["view"](user=user).request.user is user


def test_a_refusing_kwargs_reaches_the_caller_of_either_half() -> None:
    def refuses() -> Any:
        raise NotPermitted("no club")

    for resolver in offline_pair(kwargs=refuses).values():
        with pytest.raises(NotPermitted, match="no club"):
            resolver(user=User(username="u"), call_context={})


async def _async_kwargs() -> dict[str, Any]:
    return {}


@pytest.mark.parametrize("build", [offline_pair, offline_view], ids=["pair", "view"])
def test_a_kwargs_no_call_could_answer_is_refused_when_built(build: Any) -> None:
    with pytest.raises(ImproperlyConfigured, match="is async"):
        build(kwargs=_async_kwargs)
    with pytest.raises(ImproperlyConfigured, match="which no call fills"):
        build(kwargs=lambda *, tenant: {})
