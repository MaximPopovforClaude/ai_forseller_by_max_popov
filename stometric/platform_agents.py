"""Compatibility for the separate API-backed public edition."""
from contextlib import contextmanager, nullcontext


class AgentDenied(PermissionError):
    pass


class AgentAlreadyStarted(RuntimeError):
    pass


class _Result:
    uncertain = False

    def result(self, value):
        pass

    def provenance(self):
        return None


def for_route(key, c, shop_id, role, source, **options):
    return nullcontext()


def context_kwargs(c, actor_id=None):
    return {
        "actor_id": actor_id if actor_id is not None else getattr(c, "_ai_actor_id", None),
        "scheduled": getattr(c, "_ai_trusted_scheduled", False) is True,
    }


def current():
    return None


@contextmanager
def execution(*args, **kwargs):
    yield _Result()


def specialist(role):
    return nullcontext()


def recover(c, shop):
    pass


def receipt_state(c, shop, source, reference):
    return None
