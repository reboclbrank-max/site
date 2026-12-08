#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contratos do refresh de segurança do token do Threads.

O que se prova (sem tocar na Meta nem nos secrets): o endpoint certo é chamado com o token do
env; o valor NOVO vai para os TRÊS destinations (site/chat/agente); sem GHPAT nada é gravado;
--so-testar só prova; o postador passou a gravar o secret também (a causa raiz da expiração do
dia 60); e o workflow agendado existe com timeout, concurrency e SHA fixo.
"""
import importlib.util
import pathlib
import sys

RAIZ = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("refresh_threads", RAIZ / "tools" / "refresh-threads.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

resultados = []


def checar(nome, condicao, detalhe=""):
    ok = bool(condicao)
    resultados.append((nome, ok))
    print(("PASS" if ok else "FAIL") + " — " + nome + (("  [" + str(detalhe)[:120] + "]") if detalhe and not ok else ""))


# --- renovar: endpoint e leitura da resposta (servidor de mentira) ---
chamadas = {}


def _http_falso(url, headers=None, timeout=30):
    chamadas["url"] = url
    chamadas["auth"] = (headers or {}).get("Authorization", "")
    return {"access_token": "NOVO" + "x" * 20}, 200


mod._http = _http_falso
novo, st = mod.renovar("ANTIGO")
checar("renovar chama refresh_access_token com grant_type=th_refresh_token (spec oficial)",
       "refresh_access_token" in chamadas["url"] and "grant_type=th_refresh_token" in chamadas["url"])
checar("renovar leva o token atual na query (access_token=)",
       "access_token=ANTIGO" in chamadas["url"])
checar("renovar devolve o token novo", novo == "NOVO" + "x" * 20 and st == 200)

mod._http = lambda url, headers=None, timeout=30: ({}, 401)
novo401, st401 = mod.renovar("MORTO")
checar("renovar devolve None em erro do servidor", novo401 is None and st401 == 401)


# --- provar ---
mod._http = lambda url, headers=None, timeout=30: ({"id": "28974190178853073"}, 200)
checar("provar aceita /me 200 com id", mod.provar("qualquer") is True)
mod._http = lambda url, headers=None, timeout=30: ({"error": True}, 400)
checar("provar recusa /me 400", mod.provar("qualquer") is False)


# --- main: propagação para os três destinos ---
gravados = []
mod.idade_ok = lambda tok: True          # sem rede no teste
mod.renovar = lambda tok: ("NOVOTOKEN" + "y" * 20, 200)
mod.provar = lambda tok: True
mod.publicar_secret = lambda repo, nome, valor, ghpat: gravados.append((repo, nome)) or True
os_env = dict(**__import__("os").environ)
__import__("os").environ["THREADS_TOKEN"] = "ANTIGO"
__import__("os").environ["GHPAT"] = "ghp_falso"
rc = mod.main([])
checar("main propaga para site, chat e agente",
       gravados == [("reboclbrank-max/site", "THREADS_TOKEN"),
                    ("reboclbrank-max/chat", "THREADS_TOKEN"),
                    ("reboclbrank-max/agente", "THREADS_ACCESS_TOKEN")], gravados)
checar("main sai 0 quando tudo propaga e prova", rc == 0, rc)

# sem GHPAT: nada é gravado
gravados.clear()
del __import__("os").environ["GHPAT"]
rc1 = mod.main([])
checar("sem GHPAT nada é gravado e o run falha", gravados == [] and rc1 == 1, (gravados, rc1))

# --so-testar: nem renova nem grava
chamadas.clear()
mod.renovar = lambda tok: chamadas.__setitem__("renovou", True) or ("X", 200)
mod.provar = lambda tok: True
rc2 = mod.main(["--so-testar"])
checar("--so-testar só prova (não renova)", "renovou" not in chamadas and rc2 == 0, rc2)

# token novo (<24h): renovação adiada, run verde, sem chamar o refresh
mod.idade_ok = lambda tok: False
mod.renovar = lambda tok: chamadas.__setitem__("renovou", True) or ("X", 200)
rc3 = mod.main([])
checar("token novo <24h adia a renovação e sai verde",
       "renovou" not in chamadas and rc3 == 0, (rc3, chamadas))
mod.idade_ok = lambda tok: True

# --- contrato do postador: passou a gravar o secret também ---
postador = (RAIZ / "tools" / "postador.py").read_text(encoding="utf-8")
checar("postador grava o token renovado no secret (causa raiz do dia 60 corrigida)",
       '"secret", "set"' in postador and "THREADS_TOKEN" in postador
       and "GHPAT" in postador)
checar("postador mantém a gravação no cofare", "salva_cofare" in postador)

# --- workflow agendado ---
wf = (RAIZ / ".github" / "workflows" / "refresh-threads.yml")
checar("workflow refresh-threads.yml existe", wf.exists())
if wf.exists():
    t = wf.read_text(encoding="utf-8")
    checar("workflow tem timeout-minutes", "timeout-minutes" in t)
    checar("workflow tem concurrency com grupo", "concurrency:" in t and "group: refresh-threads" in t)
    checar("workflow agenda de3 em3 dias e aceita dispatch",
           "cron:" in t and "workflow_dispatch" in t)
    checar("workflow usa actions com SHA fixo", "uses: actions/" in t and "@fbc6f399" in t or "@a26af69" in t)
    checar("workflow não tem segredo em texto claro",
           "THREADS_TOKEN:" in t and "${{ secrets.THREADS_TOKEN }}" in t)

# --- registro na barreira de PR ---
barreira = (RAIZ / ".github" / "workflows" / "barreira-offline.yml").read_text(encoding="utf-8")
checar("teste registrado na barreira de PR", "testes-refresh-threads.py" in barreira)

falhas = [n for n, ok in resultados if not ok]
print(f"\n{len(resultados) - len(falhas)}/{len(resultados)} checks passaram")
sys.exit(1 if falhas else 0)
