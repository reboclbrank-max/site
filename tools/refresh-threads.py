#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Renova o token do Threads (60 dias) antes do vencimento e propaga para os três secrets.

POR QUE EXISTE (08/12/2026): o postador já renovava após cada post, mas gravava SÓ no cofare —
o secret THREADS_TOKEN (que o env prioriza) ficava parado até o token original vencer no dia 60
(medido: expirou em 22/11/2026). Este é o refresh de segurança: roda agendado mesmo sem posts,
chama refresh_access_token e grava o valor NOVO em site, chat e agente.

Uso:
  python3 tools/refresh-threads.py              # renova + propaga + prova
  python3 tools/refresh-threads.py --so-testar  # só prova o token atual (sem renovar)

Nenhum valor é impresso: só booleanos e códigos de status.
"""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

DESTINOS = (
    ("reboclbrank-max/site", "THREADS_TOKEN"),
    ("reboclbrank-max/chat", "THREADS_TOKEN"),
    ("reboclbrank-max/agente", "THREADS_ACCESS_TOKEN"),
)


def _http(url, headers=None, timeout=30):
    """GET JSON; devolve (dict, status). Nunca imprime corpo."""
    h = {"User-Agent": "refresh-threads"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
        return json.loads(r.read().decode()), r.status
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode()), e.code
        except Exception:
            return {}, e.code
    except Exception:
        return {}, 0


def renovar(tok):
    """refresh_access_token com o token atual (grant_type=threads_access_token)."""
    url = ("https://graph.threads.net/refresh_access_token"
           "?grant_type=threads_access_token")
    d, st = _http(url, headers={"Authorization": "Bearer " + tok})
    novo = d.get("access_token")
    return (novo, st) if (novo and st == 200) else (None, st)


def provar(tok):
    """Prova de vida: /v1.0/me responde 200 com o token."""
    d, st = _http("https://graph.threads.net/v1.0/me?fields=id&access_token="
                  + urllib.parse.quote(tok))
    return st == 200 and bool(d.get("id"))


def publicar_secret(repo, nome, valor, ghpat):
    """Grava o valor em um secret via gh CLI (criptografia canônica do gh)."""
    try:
        r = subprocess.run(
            ["gh", "secret", "set", nome, "-R", repo, "--body", valor],
            env={**os.environ, "GH_TOKEN": ghpat, "GH_PROMPT_DISABLED": "1"},
            capture_output=True, timeout=60)
        return r.returncode == 0
    except Exception:
        return False


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    so_testar = "--so-testar" in argv
    tok = os.environ.get("THREADS_TOKEN", "")
    if not tok:
        print("threads: False | motivo: THREADS_TOKEN ausente no env")
        return 1

    if so_testar:
        ok = provar(tok)
        print("threads prova:", ok)
        return 0 if ok else 1

    novo, st = renovar(tok)
    if not novo:
        print(f"threads renovacao: False | http={st}")
        return 1

    ghpat = os.environ.get("GHPAT", "")
    if not ghpat:
        print("threads propagacao: False | motivo: GHPAT ausente no env")
        return 1

    resultados = {}
    for repo, nome in DESTINOS:
        resultados[f"{repo.split('/')[-1]}/{nome}"] = publicar_secret(repo, nome, novo, ghpat)

    ok_prova = provar(novo)
    print("threads renovacao: True")
    for k, v in resultados.items():
        print(f"threads secret {k}:", v)
    print("threads prova do novo:", ok_prova)
    return 0 if (ok_prova and all(resultados.values())) else 1


if __name__ == "__main__":
    sys.exit(main())
