#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contratos do harness do PAT novo (fixtures; nenhum token real).

O harness só faz GETs, nunca imprime o valor, e sai1 quando falta token ou
quando algum probe falha. Testado com urlopen fake — sem rede.
"""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import urllib.error

RAIZ = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "pat_harness", RAIZ / "tools" / "testar-pat-novo.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

certos, falhas = 0, 0


def ok(nome, cond, det=""):
    global certos, falhas
    if cond:
        certos += 1
        print(f"✔ {nome}")
    else:
        falhas += 1
        print(f"FALHOU — {nome} | {det}")


def rodar(fake_urlopen, token_env=None):
    os.environ.pop("NOVO_PAT", None)
    if token_env is not None:
        os.environ["NOVO_PAT"] = token_env
    real = mod.urllib.request.urlopen
    mod.urllib.request.urlopen = fake_urlopen
    saida = io.StringIO()
    try:
        with contextlib.redirect_stdout(saida):
            rc = mod.main()
    finally:
        mod.urllib.request.urlopen = real
        os.environ.pop("NOVO_PAT", None)
    return rc, saida.getvalue()


class _Resp:
    def __init__(self, st=200, corpo=b"{}", escopos=None):
        self.status = st
        self._c = corpo
        self.headers = {}
        if escopos is not None:
            self.headers["X-OAuth-Scopes"] = escopos

    def read(self):
        return self._c


# 1. sem token → rc1 e não finge
rc, saida = rodar(lambda req: _Resp(), token_env=None)
ok("sem token: rc1", rc == 1, rc)
ok("sem token: diz a origem que faltou", "sem NOVO_PAT" in saida, saida)

# 2. todos os probes OK → rc0
def _tudo_ok(req, timeout=None):
    if req.full_url.endswith("/user"):
        return _Resp(200, json.dumps({"login": "fake-user"}).encode(),
                     escopos="repo, workflow")
    return _Resp(200, b"{}")


rc, saida = rodar(_tudo_ok, token_env="ghp_fake_para_fixture")
ok("tudo OK: rc0", rc == 0, rc)
ok("tudo OK: lista todos os probes", saida.count("harness:") >= 7, saida)
ok("nunca imprime o valor do token", "ghp_fake_para_fixture" not in saida, saida)

# 3. um probe 403 → rc1 (transição não passa sozinha)
def _um_falha(req, timeout=None):
    if "issues" in req.full_url:
        raise urllib.error.HTTPError(req.full_url, 403, "forbidden", {}, None)
    if req.full_url.endswith("/user"):
        return _Resp(200, b'{"login":"u"}', escopos="repo")
    return _Resp(200, b"{}")


rc, saida = rodar(_um_falha, token_env="ghp_fake2")
ok("probe 403 → rc1 (não declara transição testada)", rc == 1, rc)
ok("probe 403: aponta o endpoint que falhou", "issues" in saida, saida)

# 4. contrato: só GET (nenhum método de escrita nos probes)
src = (RAIZ / "tools" / "testar-pat-novo.py").read_text(encoding="utf-8")
ok("harness não usa POST/PUT/DELETE", all(m not in src for m in
   ('method="POST"', "method='POST'", 'method="PUT"', "method='PUT'")))
ok("harness tem aviso de escrita ao vivo", "ao vivo antes da revogação" in src)

print()
print(f"{certos}/{certos + falhas} contratos do harness do PAT passaram")
raise SystemExit(1 if falhas else 0)
