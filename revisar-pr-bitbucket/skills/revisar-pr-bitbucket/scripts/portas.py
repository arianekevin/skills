import json, re

LIMIT = 300


def flat(text, size):
    return " ".join(str(text or "").split())[:size]


def method_name(text):
    return flat(re.split(r"[#.:]", flat(text, 300).split("(")[0].strip())[-1], 100)


def identity(door):
    path = re.split(r":\d", door["onde"])[0].strip().removeprefix("./")
    return path, method_name(door.get("metodo")), flat(door.get("distinta_por"), 60).lower()


class Known:
    def __init__(self, history=None):
        self.doors, self.by_method, self.by_place = {}, {}, {}
        if history and history.exists():
            for line in history.read_text(errors="replace").splitlines():
                try:
                    v = json.loads(line)
                    found = [d for d in v.get("portas_abertas") or [] if isinstance(d, dict) and d.get("onde")]
                except (ValueError, AttributeError, TypeError):
                    continue
                for d in found:
                    self.add({**d, "chave": self.key(d)}, v.get("pr"))

    def key(self, door):
        if door.get("chave"):
            return door["chave"]
        path, method, other = identity(door)
        if not method:
            return self.by_place.get(door["onde"], door["onde"])
        if (path, method, other) in self.by_method:
            return self.by_method[path, method, other]
        if not other and self.by_place.get(door["onde"]) == door["onde"]:
            return door["onde"]
        return "#".join(p for p in (path, method, other) if p)

    def add(self, door, pr):
        k = door["chave"]
        self.doors.pop(k, None)
        self.doors[k] = {**door, "pr": pr}
        self.by_place.setdefault(door["onde"], k)
        if method_name(door.get("metodo")):
            self.by_method[identity(door)] = k

    def register(self, doors, pr):
        out, repeated = {}, []
        for d in doors:
            k = self.key(d)
            if k in out:
                out[k]["o_que"] = f"{out[k]['o_que']}; {d['o_que']}"[:600]
                continue
            if k in self.doors:
                repeated.append(k)
            out[k] = {**d, "chave": k}
        for d in out.values():
            self.add(d, pr)
        return list(out.values()), repeated

    def write(self, target, checked=None):
        if not self.doors:
            return 0
        try:
            checked = json.loads(checked.read_text()) if checked else {}
        except (OSError, ValueError):
            checked = {}
        kept = sorted(list(self.doors.items())[-LIMIT:], key=lambda kv: (identity(kv[1]), kv[1]["onde"]))
        rows = [f"{len(kept)} portas registradas" + (f" (as mais recentes de {len(self.doors)})" if len(kept) < len(self.doors) else "")]
        for k, d in kept:
            _, method, other = identity(d)
            state = checked.get(k) or {}
            fix = (f"o PR #{state.get('pr')} corrige" if state.get("estado") == "pr_corrige" and state.get("pr")
                   else "já corrigida no destino" if state.get("estado") == "corrigida" else "")
            rows.append(" | ".join(x for x in (f"- {d['onde']}", method and f"método {method}", other and f"distinta por: {other}",
                                               flat(d.get("o_que"), 200), f"achada no #{d['pr']}", fix) if x))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(rows) + "\n")
        return len(kept)
