#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Harness do PAT novo — SÓ LEITURAS, nunca imprime o token (ponto2,10/12).

Uso:  NOVO_PAT=... python3 tools/testar-pat-novo.py
(o valor vem do env; se não vier, tenta /tmp/novo-pat — arquivo temporário
que o dono apaga depois). Imprime tabela de capacidades (login, escopos se
clássico, e um probe GET por endpoint que os fluxos usam). Nada é escrito.

Ordem do dono: criar → inserir → RODAR ESTE HARNESS + testes ao vivo →
só entao pedir revogação do antigo. Transição NÃO é declarada testada sem
os testes reais com o token novo.
"""
import json
import os
import sys
import urllib.error
import urllib.request

PROBES = [
    ("autenticação (/user)", "https://api.github.com/user"),
    ("contents base (cofare/lock)",
     "https://api.github.com/repos/reboclbrank-max/base/contents/ferramentas/cofare.json"),
    ("workflows do site (lista)",
     "https://api.github.com/repos/reboclbrank-max/site/actions/workflows"),
    ("runs do site (vigia)",
     "https://api.github.com/repos/reboclbrank-max/site/actions/workflows/vigia-renovacao.yml/runs?per_page=1"),
    ("issues do site (redes-sociais)",
     "https://api.github.com/repos/reboclbrank-max/site/issues?per_page=1"),
    ("releases do site (medir-marketing)",
     "https://api.github.com/repos/reboclbrank-max/site/releases?per_page=1"),
    ("dispatch/chat legível (chat main)",
     "https://api.github.com/repos/reboclbrank-max/chat"),
]


def ler_token():
    tok = os.environ.get("NOVO_PAT", "").strip()
    if tok:
        return tok, "env NOVO_PAT"
    p = "/tmp/novo-pat"
    if os.path.exists(p):
        return open(p, encoding="utf-8").read().strip(), "arquivo /tmp/novo-pat"
    return "", ""


def main():
    token, origem = ler_token()
    if not token:
        print("harness: False | motivo: sem NOVO_PAT (env) nem /tmp/novo-pat")
        return 1
    print("harness: origem do token:", origem or "?", "| valor nunca impresso")
    resultados = []
    escopos = None
    for nome, url in PROBES:
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "pat-harness"})
        try:
            r = urllib.request.urlopen(req, timeout=20)
            st = r.status
            if escopos is None and nome.startswith("autenticação"):
                escopos = r.headers.get("X-OAuth-Scopes") or "(fine-grained: sem header de escopos)"
                try:
                    login = json.loads(r.read().decode()).get("login", "?")
                except Exception:
                    login = "?"
                print("harness: login:", login, "| escopos:", escopos)
            resultados.append((nome, st in (200, 201)))
            print(f"harness: {nome}: {'OK' if st in (200, 201) else 'FALHOU'} (http {st})")
        except urllib.error.HTTPError as e:
            resultados.append((nome, False))
            print(f"harness: {nome}: FALHOU (http {e.code})")
        except Exception as e:
            resultados.append((nome, False))
            print(f"harness: {nome}: FALHOU ({type(e).__name__})")
    ok = all(v for _, v in resultados)
    print("harness: leituras todas OK:", ok,
          "| escrita/dispatch NÃO testados aqui (fazer ao vivo antes da revogação)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
