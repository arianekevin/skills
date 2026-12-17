#!/usr/bin/env python3
import argparse, json, os, sys, urllib.parse

import porta_tracker


def ids_do_link(link):
    u = urllib.parse.urlparse(link)
    q = urllib.parse.parse_qs(u.query)
    if q.get("issue"):
        return q["issue"], None, None
    if "/issue/" in u.path:
        return [u.path.split("/issue/")[1].split("/")[0]], None, None
    return None, q["q"][0], ("youtrack" if "youtrack" in u.netloc or "/youtrack" in u.path else "engage")


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--query")
    g.add_argument("--url")
    g.add_argument("--ids", nargs="+")
    ap.add_argument("--adaptador")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    try:
        t = porta_tracker.abrir(ensaio=True)
    except porta_tracker.SemPorta as e:
        sys.exit(str(e))

    ids, query, adaptador = a.ids, a.query, a.adaptador
    if a.url:
        ids, query, adaptador = ids_do_link(a.url)
    if ids is None:
        try:
            ids = [i.chave for i in t.buscar(query, limite=500, adaptador=adaptador)]
        except Exception as e:
            sys.exit(f"busca '{query}' no {adaptador or t.config.padrao} falhou: {type(e).__name__}: {str(e)[:200]}")

    falhou = 0
    for id_ in ids:
        try:
            ticket = t.exigir_ticket(id_)
            d = porta_tracker.como_json(ticket, t.comentarios(id_), link=t.link_web(id_),
                                        tracker=t.adaptador_de(id_).nome)
        except Exception as e:
            falhou += 1
            print(f"{id_} | ERRO {type(e).__name__}: {str(e)[:160]}", file=sys.stderr)
            continue
        with open(os.path.join(a.out, f"{id_}.json"), "w") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        print(porta_tracker.linha(d))
    sys.exit(1 if falhou else 0)


if __name__ == "__main__":
    main()
