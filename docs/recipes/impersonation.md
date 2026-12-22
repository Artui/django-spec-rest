# Impersonation

A support agent calls the API as the customer who reported a problem: the
customer's rows, the customer's permissions, and the agent on record as who is
really there. The kernel's
[`Impersonating`][django_service_specs.types.impersonating.Impersonating] is
that principal, an `actor` logged in as a `subject`, and `get_principal` is how
a view or viewset is handed one.

**Starting and stopping are yours.** This package ships no route, session key
or token claim for either: it reads what `get_principal(request)` answers, on
each request.

## Who may impersonate whom

```python
--8<--
tests/recipes/impersonation.py:policy
--8<--
```

Name it in the settings, as a dotted path:

```python
SERVICE_SPECS_IMPERSONATION_POLICY = "yourapp.impersonation.may_impersonate"
```

The setting is the kernel's, so every transport of the project meets the same
policy. It is asked before the customer becomes `request.user`, and by the
kernel again on every call. **With no policy set every impersonation is
refused**, so a hook alone opens nothing. The person the policy refuses stays
`request.user`, and is answered as DRF's `permission_denied` answers: a caller
nobody authenticated is asked to sign in (401 with the challenge, or 403 where
the first authenticator sends none), anyone else gets 403.

## Starting and stopping

With session authentication the customer's key can live in the session, beside
the agent's own login:

```python
--8<--
tests/recipes/impersonation.py:session
--8<--
```

Both are plain Django views, POST and behind Django's CSRF check, so their
`request.user` is the agent. `start` asks the policy so that a refusal is told
at once, and answers a customer who does not exist as one who may not be
impersonated. The answer is not remembered: the calls that follow ask again, so
a right withdrawn stops the next one.

An API on tokens has nothing to start. The hook reads who to act as from the
request: a header, as the example project does, or a claim of the token.

## The hook

```python
--8<--
tests/recipes/impersonation.py:hook
--8<--
```

[`get_principal(request)`][django_spec_rest.views.principal_mixin.PrincipalMixin.get_principal]
is on every view, viewset and per-action mixin of this package. It answers whom
the request runs as, `request.user` unless overridden, and may be passed to
`as_view(get_principal=...)` as a function of the request:

- **An `Impersonating`** runs the call as its subject, who becomes
  `request.user`.
- **An [`ActingFor`][django_service_specs.authorization.acting_for.ActingFor]**
  is an agent acting for a person. Every link must pass the spec's checks, the
  spec's callables read the whole chain as `user`, and `request.user` stays
  whom DRF authenticated.
- **A user** runs the call as that user, and `request.user` is left alone.
- **`None`** names nobody and is refused with `ImproperlyConfigured`. An
  anonymous caller is `request.user`, which is what to answer.

Inside the hook `request.user` is still whom DRF authenticated. The hook is
asked once per request, and is sync: `as_view()` refuses an `async def` one. It
may refuse with the kernel's `NotPermitted` or `PrincipalUnavailable`, both a
403, or with any exception DRF answers. A deactivated account is refused too,
whichever person of the pair or the chain it is. A schema generator may ask the
hook with a mock request, which has no session, so read it with `getattr`.

**List this package's mixin before DRF's own view.** On a viewset of DRF's
alone, or behind it in the bases, the hook is never asked, and the first call
of a spec raises `ImproperlyConfigured` instead of running as `request.user`.
A mixin of your own that defines the hook goes before this package's view:
`as_view()` refuses one listed after it, which would never be asked.

```python
--8<--
tests/recipes/impersonation.py:routes
--8<--
```

## What `request.user` is, and when

DRF authenticates its own request, and the subject takes the seat there. So
`initial()`, `permission_classes`, the throttles, `get_queryset()`, the
handler, the spec's checks and its service all read the customer.

- **Code ahead of DRF's request reads whom Django authenticated**: `setup()`,
  and a Django mixin's `dispatch()`, such as `UserPassesTestMixin`. For a token
  that is an anonymous user. Put a check about the customer in
  `permission_classes` or on the spec.
- **Throttles count the customer's requests**, `UserRateThrottle` for one,
  because they read `request.user`. For a chain they count the authenticated
  person's.
- **`request.auth` stays the transport's**: the agent's token or `None`, never
  the customer's. A scope check reading it judges the agent.
- **The customer stays `request.user` afterwards**, on Django's request too, so
  a middleware reading it once the view has answered, such as an access log,
  sees the customer. One recording the agent reads `request.user` before it
  calls the view.

## A chain and `permission_classes`

A view's `permission_classes` are DRF's, asked once about `request.user`, so for
an `ActingFor` they judge **the authenticated person alone**. A check every link
must pass belongs in the spec's `permissions`, where the kernel asks it of each
link in turn. [`DRFPermissionCheck`](permissions.md) puts a DRF class there: for
each link the class reads that link as `request.user` and as
`view.request.user`, on copies, and the live request keeps its own user.

An impersonation needs no such care: both places judge the customer.

## Naming the actor

A service, a selector, a check or a context provider that declares
`impersonator` is handed the actor, and `None` on any other call:

```python
--8<--
tests/recipes/impersonation.py:record
--8<--
```

The name is reserved, so no client can send it: a parameter or a serializer
field called `impersonator` is refused.

## Refusing an operation

```python
--8<--
tests/recipes/impersonation.py:opt_out
--8<--
```

`allow_impersonation=False` answers an impersonated call 403, before the view's
`permission_classes` are asked. An action with several specs is refused there
when each of them opts out, and otherwise by the kernel once one is chosen.
Opt out what belongs to the person alone, and **whatever writes the login
session**: a service calling Django's `login()` on the request would write the
customer into the agent's session.

**OPTIONS** answers 200 with that method left out of `actions`, as it does for
any caller the spec refuses, and the browsable API offers no form for it. An
impersonation the policy refuses is refused on OPTIONS as on any method.

## A second call of your own

`request.user` is the customer alone, so handing it to the kernel's `dispatch`
would run an impersonated call without the policy, the opt-out or
`impersonator`. Hand on what the hook answered:

```python
dispatch(SPEC, principal=self.handed_principal(request), arguments={})
```

[`handed_principal`][django_spec_rest.views.principal_mixin.PrincipalMixin.handed_principal]
is `request.user` where the view has no hook.

## Off HTTP

`dispatch` takes either principal directly.
[`build_offline_context`][django_spec_rest.service_specs.build_offline_context.build_offline_context]
takes them too, for a spec that reads a DRF request or view:

- **An `Impersonating`** is refused there where the policy refuses it, else its
  subject is `context.request.user`. `context.user` stays the pair, which is
  the principal to hand `dispatch`.
- **An `ActingFor`** is `context.request.user` whole, as it is `user` in the
  call's pool, so code written for one person fails instead of answering for
  one link. `DRFPermissionCheck` still asks its classes about one link at a
  time.
