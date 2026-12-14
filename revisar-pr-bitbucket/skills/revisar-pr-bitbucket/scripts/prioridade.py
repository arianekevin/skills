import json, os, urllib.parse, urllib.request

INTERNAL_REQUESTERS = {s.strip() for s in os.environ.get("REVISOR_SOLICITANTES_INTERNOS", "NectarCRM,Time QA").split(",") if s.strip()}
UNKNOWN = (5, 9, float("inf"))
_known = {}


def _fields(ticket):
    url = (os.environ.get("YOUTRACK_URL", "").rstrip("/") + f"/api/issues/{ticket}?"
           + urllib.parse.urlencode({"fields": "customFields(name,value(name))"}))
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {os.environ.get('YOUTRACK_API_TOKEN', '')}",
                                               "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return {c.get("name"): c.get("value") for c in json.load(r).get("customFields", [])}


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
