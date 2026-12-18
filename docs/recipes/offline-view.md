# A stand-in view for MCP and agents

A spec written for DRF often reads a view. A permission class scopes by a
route capture in `has_permission`:

```python
class IsClubMember(BasePermission):
    def has_permission(self, request, view):
        return request.user.clubs.filter(pk=view.kwargs["club_pk"]).exists()
```

A `kwargs` provider may declare `(view, request)` as well. Served off REST, by
django-spec-mcp or django-spec-agents, no URLconf captures `club_pk`, so the
server has to supply the view itself. Where moving every such spec to a kernel
`PermissionCheck` and declared reads is not practical, `offline_view` builds
that stand-in view, and the same value serves both mounts.

## Build it once

```python
from django_spec_rest import offline_view


def club(*, request):
    return {} if request is None else {"club_pk": request.headers.get("X-Club")}


CLUB_VIEW = offline_view(kwargs=club)
```

`kwargs` is called once per call. It is handed whichever of `user` (the
principal) and `request` (the Django request the call arrived on, `None` where
there is none) it declares, and its answer becomes `view.kwargs`. A
registered seed resolves on every call to every spec on the mount, whether or
not the spec reads `view`, so `kwargs` answers a call without the header, or
with no request, rather than raising: here the permission class then refuses,
and a spec that never reads the view is not stopped.

`view.action` is the call's action, which both mounts set to the tool's name,
as on the view `DRFPermissionCheck` builds itself; `action="..."` overrides it
for every call. The view's `request` is a DRF `Request` over the call's
request, so headers and the session read as on HTTP, and its `user` is the
principal.

`offline_view` refuses an async `kwargs`, and one requiring any other name,
when it is built: a seed resolver sees no other seed, so nothing could fill it.

## Mount it

The value is a seed resolver registered under `view`. Each mount takes it
unchanged.

**django-spec-mcp**: a pool seed of the server.

```python
from django_service_specs import PoolSeeds
from django_spec_mcp import MCPServer

server = MCPServer(..., pool_seeds=PoolSeeds().extend(view=CLUB_VIEW))
```

**django-spec-agents**: a call seed of the toolset. The toolset registers
`view` from the run's context itself, so `pool_seeds` refuses it; a
`call_seeds` entry replaces the call's view instead.

```python
from django_spec_agents.spec_tools import SpecToolset


class ClubToolset(SpecToolset):
    def call_seeds(self, *, ctx, tool_name):
        return {"view": CLUB_VIEW}
```

## What reads it

- **`DRFPermissionCheck`** asks its classes against this view as it is, so
  `view.kwargs["club_pk"]` is the header's value. A carried view is never
  refilled from `route_reads`; that fill is for the view the check builds
  itself. The request it asks is the offline one built for the principal over
  the call's request, as described under
  [DRF permission classes](permissions.md#off-http).
- **A provider declaring `view`** is handed the same object the check asked.
- **Over REST** nothing changes: the route's own view is the call's, and the
  seed is not registered there.

The behaviour on both mount shapes (a member admitted, another club's caller
refused, the provider and the check handed one view) is held by
`tests/service_specs/test_offline_view.py`, which dispatches through the
kernel with the seeds each mount registers.

## When the caller names the scope

`offline_view` is for a scope the server picks, such as a header. When the
caller picks it (the club or row an MCP tool or an agent names), a seed
resolver cannot help, since it never sees the call's arguments. The kernel's
`ContextArguments` takes the scope as arguments of the call and builds the stand-in view from
them. The spec reads its view as before:

```python
--8<--
tests/recipes/caller_picks_the_scope.py:spec
--8<--
```

Declare the arguments on a copy, whose `build` returns the view for the club
the caller named:

```python
--8<--
tests/recipes/caller_picks_the_scope.py:copy
--8<--
```

The HTTP route keeps the original spec, whose view is the request's. The MCP
or agent mount registers the copy, so the tool lists `club` as a required
argument. `build` runs before any check, so it scopes its lookup to the
caller: a club the caller is not in raises the same not-found as one that does
not exist, and tells nothing about which exist. `dispatch` answers a missing row
`kind="not_found"`; `check_call` and `bind_arguments` raise it as
`ContextRowNotFound`, a `ServiceNotFound`.

`tests/recipes/test_caller_picks_the_scope.py` serves the one spec over HTTP
and, through the copy, from the caller's arguments.

## Which to use

- **A new spec**: declare the scope as `reads`. A provider and a check are
  handed the arguments by name and need no view.
- **The server picks the scope** (a header, the token): `offline_view`.
- **The caller picks the scope and the spec reads its view**:
  `ContextArguments`.
