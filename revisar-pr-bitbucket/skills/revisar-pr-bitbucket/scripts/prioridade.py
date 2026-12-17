import os

import porta_tracker

INTERNAL_REQUESTERS = {s.strip() for s in os.environ.get("REVISOR_SOLICITANTES_INTERNOS", "NectarCRM,Time QA").split(",") if s.strip()}
UNKNOWN = (5, 9, float("inf"))
_known = {}


def _fields(ticket):
    return porta_tracker.campos_crus(porta_tracker.abrir(ensaio=True).exigir_ticket(ticket))


def rank_from_fields(fields):
    priority = fields.get("Priority")
    priority = (priority.get("name") or "") if isinstance(priority, dict) else ""
    level = int(priority[0]) if priority[:1].isdigit() else 9
    requesters = fields.get("Solicitante") or []
    requesters = {r.get("name") for r in (requesters if isinstance(requesters, list) else [requesters]) if isinstance(r, dict)}
    client = bool(requesters - INTERNAL_REQUESTERS)
    in_version = bool(fields.get("Versão"))
    if level == 1 and client:
        group = 0
    elif in_version:
        group = 1
    elif level == 1:
        group = 2
    else:
        group = 3 if client else 4
    deadline = fields.get("PrazoSLA")
    return group, level, deadline if isinstance(deadline, int) else float("inf")


def ticket_rank(ticket):
    if ticket not in _known:
        try:
            _known[ticket] = rank_from_fields(_fields(ticket))
        except Exception:
            _known[ticket] = UNKNOWN
    return _known[ticket]


def tickets_rank(tickets):
    return min((ticket_rank(t) for t in tickets), default=UNKNOWN)
