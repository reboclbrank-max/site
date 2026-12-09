#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contratos do refresh de segurança do token do Threads.

O que se prova (sem tocar na Meta nem nos secrets de verdade): endpoint e grant
oficiais; propagação para os TRÊS destinos; falha da Meta = run vermelho; falha em
um secret = run vermelho; token novo é renovado (comportamento provado no run
47979805360); vencimento próximo (<20d) = run vermelho; adiar não conta como
renovação; cópias locais sincronizam quando existem; o postador grava o valor NOVO
no secret; e o workflow tem alerta ntfy em `if: failure()`.
"""
import importlib.util
import pathlib
import sys
import tempfile

RAIZ = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("refresh_threads", RAIZ / "tools" / "refresh-threads.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

# Trava: nos testes de fluxo do main ela é stubada (sem rede, sem esperas);
# os testes de lock próprios (seção "Trava de renovação") restauram a real.
_adq_real, _lib_real = mod.adquirir_lock, mod.liberar_lock
_mt_real = mod.minha_trava
_est_real = mod.estender_trava
mod.adquirir_lock = lambda *a, **k: True
mod.liberar_lock = lambda *a, **k: True
mod.minha_trava = lambda *a, **k: True  # sem trava no fluxo stubado
mod.estender_trava = lambda *a, **k: True
_ler_pat_real = mod._ler_pat_local  # guardado p/ teste de auto-reparo
mod._ler_pat_local = lambda: ""  # o PAT real do dono nunca entra nos testes
# Guarda anti-obsolescência: por padrão "sem token_id no cofre" (fail-open),
# para que os testes de fluxo não dependam de rede; casos dedicados abaixo.
mod.ler_token_id = lambda pat: (None, None, 200)

resultados = []


def checar(nome, condicao, detalhe=""):
    ok = bool(condicao)
    resultados.append((nome, ok))
    print(("PASS" if ok else "FAIL") + " — " + nome + (("  [" + str(detalhe)[:120] + "]") if detalhe and not ok else ""))


# --- renovar: endpoint e leitura da resposta (servidor de mentira) ---
chamadas = {}


def _http_falso(url, headers=None, timeout=30):
    chamadas["url"] = url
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


# --- idade_ok: token novo com vida folgada é renovado (prova do run 47979805360) ---
import time as _time
_agora = _time.time()
mod._http = lambda url, headers=None, timeout=30: (
    {"data": {"issued_at": _agora - 120, "expires_at": _agora + 60 * 86400, "is_valid": True}}, 200)
checar("token de2 minutos com60d de vida pode ser renovado (como no run real)",
       mod.idade_ok("qualquer") is True)
mod._http = lambda url, headers=None, timeout=30: (
    {"data": {"issued_at": _agora - 10 * 86400, "expires_at": _agora + 5 * 86400, "is_valid": True}}, 200)
checar("token com vida curta (5d) e idade suficiente pode renovar", mod.idade_ok("qualquer") is True)
mod._http = lambda url, headers=None, timeout=30: ({}, 0)
checar("sem debug: deixa o refresh tentar (idade_ok True)", mod.idade_ok("qualquer") is True)


# --- restante_dias ---
mod._http = lambda url, headers=None, timeout=30: (
    {"data": {"expires_at": _agora + 30 * 86400}}, 200)
checar("restante_dias devolve ~30 com30d de vida", abs(mod.restante_dias("x") - 30) < 0.1)
mod._http = lambda url, headers=None, timeout=30: ({}, 400)
checar("restante_dias devolve None sem debug", mod.restante_dias("x") is None)


# --- provar ---
mod._http = lambda url, headers=None, timeout=30: ({"id": "28974190178853073"}, 200)
checar("provar aceita /me 200 com id", mod.provar("qualquer") is True)
mod._http = lambda url, headers=None, timeout=30: ({"error": True}, 400)
checar("provar recusa /me 400", mod.provar("qualquer") is False)


# --- salvar_local: sincroniza cópias quando existem (paths injetados) ---
with tempfile.TemporaryDirectory() as td:
    pth = pathlib.Path(td) / ".threads.json"
    cof = pathlib.Path(td) / "cofare.json"
    pth.write_text('{"token": "VELHO", "refresh_token": "R1", "user_id": "U"}')
    cof.write_text('{"threads": {"token": "VELHO"}}')
    mod.PTH_THREADS_LOCAL, mod.PTH_COFARE_LOCAL = pth, cof
    import json as _json
    mod.salvar_local("NOVOVALOR", "UID1")
    d1, d2 = _json.loads(pth.read_text()), _json.loads(cof.read_text())
    checar("salvar_local grava o token novo no .threads.json (600)",
           d1["token"] == "NOVOVALOR" and (pth.stat().st_mode & 0o777) == 0o600)
    checar("salvar_local preserva o refresh_token existente", d1.get("refresh_token") == "R1")
    checar("salvar_local NÃO escreve no cofre (token nunca vai para o git)", d2["threads"]["token"] == "VELHO")
    # inexistente = no-op (runner não tem estas pastas)
    mod.PTH_THREADS_LOCAL, mod.PTH_COFARE_LOCAL = pathlib.Path(td) / "nao-existe", pathlib.Path(td) / "tambem-nao"
    a, b = mod.salvar_local("X", "Y")
    checar("sem cópias locais (runner) salvar_local é no-op", a is False and b is False)
mod.PTH_THREADS_LOCAL = pathlib.Path("/home/user/tools/.threads.json")
mod.PTH_COFARE_LOCAL = pathlib.Path("/home/user/.baset/ferramentas/cofare.json")


# --- main: propagação para os três destinos ---
gravados = []
vaults = []
mod.idade_ok = lambda tok: True
mod.renovar = lambda tok: ("NOVOTOKEN" + "y" * 20, 200)
mod.provar = lambda tok: True
mod.restante_dias = lambda tok: 60.0
mod.salvar_local = lambda novo, uid: (True, True)
real_atualizar = mod.atualizar_cofare_git  # guarda a função de verdade p/ o teste real
mod.atualizar_cofare_git = lambda uid, pat, token_id=None: vaults.append(uid) or True
mod.publicar_secret = lambda repo, nome, valor, ghpat: gravados.append((repo, nome)) or True
import os as _os
_os.environ["THREADS_TOKEN"] = "ANTIGO"
_os.environ["THREADS_USER_ID"] = "UID"
_os.environ["GHPAT"] = "ghp_falso"
rc = mod.main([])
checar("main propaga para site, chat e agente",
       gravados == [("reboclbrank-max/site", "THREADS_TOKEN"),
                    ("reboclbrank-max/chat", "THREADS_TOKEN"),
                    ("reboclbrank-max/agente", "THREADS_ACCESS_TOKEN")], gravados)
checar("main chama o cofre git só para metadados (uid, sem valor)",
       vaults == ["UID"], vaults)
checar("main sai 0 quando tudo propaga, prova e salva", rc == 0, rc)

# falha ao atualizar o cofre git: run vermelho
mod.atualizar_cofare_git = lambda uid, pat, token_id=None: False
rcv = mod.main([])
checar("falha no cofre git = run vermelho", rcv == 1, rcv)
mod.atualizar_cofare_git = lambda uid, pat, token_id=None: True

# --- atualizar_cofare_git REAL: metadados SEM token no git ---
import base64 as _b64, json as _j
with tempfile.TemporaryDirectory() as td2:
    falso = {"threads": {"token": "SEGREDO-ANTIGO", "user_id": "OLD"}}
    payload = {"content": _b64.b64encode(_j.dumps(falso).encode()).decode(), "sha": "shax"}
    capturado = {}
    mod._http = lambda url, headers=None, timeout=30: (payload, 200)
    mod._put_json = lambda url, body, hdr: (capturado.update(body) or 200, {})
    okv = real_atualizar("UID-NOVA", "pat")
    escrito = _j.loads(_b64.b64decode(capturado["content"]))
    checar("cofre git real: escrita confirmada", okv is True)
    checar("cofre git real: NENHUM token no conteúdo versionado",
           "token" not in escrito.get("threads", {}) and "refresh_token" not in escrito.get("threads", {}))
    checar("cofre git real: nota aponta os Actions secrets", "secrets" in escrito["threads"].get("nota", ""))
    checar("cofre git real: user_id atualizado", escrito["threads"].get("user_id") == "UID-NOVA")

# falha da Meta: run vermelho MESMO com token ainda válido (alerta obrigatório)
mod.renovar = lambda tok: (None, 400)
mod.provar = lambda tok: True   # token ainda vale
rc1 = mod.main([])
checar("falha da Meta = run vermelho (mesmo com token vigente)", rc1 == 1, rc1)

# falha em UM secret: run vermelho
mod.renovar = lambda tok: ("NOVOTOKEN" + "y" * 20, 200)
mod.publicar_secret = lambda repo, nome, valor, ghpat: repo.endswith("chat") is False
rc2 = mod.main([])
checar("falha em um secret = run vermelho", rc2 == 1, rc2)

# vencimento próximo mesmo após renovação: run vermelho
mod.publicar_secret = lambda repo, nome, valor, ghpat: True
mod.restante_dias = lambda tok: 12.0
rc3 = mod.main([])
checar("vencimento próximo (<20d) = run vermelho", rc3 == 1, rc3)
mod.restante_dias = lambda tok: 60.0

# sem GHPAT: nada gravado e run vermelho
gravados.clear()
del _os.environ["GHPAT"]
rc4 = mod.main([])
checar("sem GHPAT nada é gravado e o run falha", gravados == [] and rc4 == 1, (gravados, rc4))
_os.environ["GHPAT"] = "ghp_falso"

# --so-testar: nem renova nem grava
chamadas.clear()
mod.renovar = lambda tok: chamadas.__setitem__("renovou", True) or ("X", 200)
mod.provar = lambda tok: True
rc5 = mod.main(["--so-testar"])
checar("--so-testar só prova (não renova)", "renovou" not in chamadas and rc5 == 0, rc5)

# adiar (estado raro) NÃO conta como renovação: não chama renovar, mas prova
mod.idade_ok = lambda tok: False
chamadas.clear()
rc6 = mod.main([])
checar("adiar não chama o refresh e prova o token (não é renovação)",
       "renovou" not in chamadas and rc6 == 0, (rc6, chamadas))
mod.idade_ok = lambda tok: True

# gancho do alerta
_os.environ["FORCAR_FALHA"] = "true"
rc7 = mod.main([])
checar("teste_alerta força falha (caminho do alerta)", rc7 == 1, rc7)
del _os.environ["FORCAR_FALHA"]


# --- contrato do postador: grava o valor NOVO (nunca o antigo) ---
postador = (RAIZ / "tools" / "postador.py").read_text(encoding="utf-8")
checar("postador grava secrets via gh (mastodon) com GHPAT",
       '"secret", "set"' in postador and "MASTODON_TOKEN" in postador and "GHPAT" in postador)
checar("postador grava secrets por STDIN (valor fora do argv)",
       '"--body"' not in postador and "input=" in postador)
checar("postador NÃO grava mais no cofre (renovador único = refresh-threads)",
       "salva_cofare" not in postador)
checar("postador NÃO renova o Threads (renovação só no refresh-threads)",
       "refresh_access_token" not in postador)


# --- Guarda anti-obsolescência (experimento08/12: secrets do job resolvem
# no INÍCIO do job — o env pode estar defasado se um escritor manual gravou
# durante a espera da trava) ---
import hashlib as _hlg, os
checar("hash_token: prefixo16 hex, determinístico e distinto",
       len(mod.hash_token("abc")) == 16
       and mod.hash_token("abc") == mod.hash_token("abc")
       and mod.hash_token("abc") != mod.hash_token("abd"))

_chamadas = {"renovou": False}
mod.renovar = lambda tok: _chamadas.__setitem__("renovou", True) or ("NOVO", 200)
mod.idade_ok = lambda tok: True
mod.provar = lambda tok: True
mod.restante_dias = lambda tok: 60.0
mod.publicar_secret = lambda repo, nome, valor, ghpat: True
mod.salvar_local = lambda novo, uid: (True, True)
mod.atualizar_cofare_git = lambda uid, pat, token_id=None: True
os.environ["THREADS_TOKEN"] = "token-ANTIGO-do-env"

_tid_cofre = mod.hash_token("token-MAIS-NOVO-que-o-env")
mod.ler_token_id = lambda pat: (_tid_cofre, 1.0, 200)
rcg = mod.main([])
checar("guarda: env defasado + cofre recente (<6h) → adiada rc0", rcg == 0, rcg)
checar("guarda: NÃO chamou renovar (nada sobrescrito)", _chamadas["renovou"] is False)

_chamadas["renovou"] = False
mod.ler_token_id = lambda pat: (_tid_cofre, 10.0, 200)
rcg = mod.main([])
checar("guarda: cofre DESATUALIZADO (>6h) → renova (falha de escrita manual não trava o cron)",
       rcg == 0 and _chamadas["renovou"] is True, rcg)

_chamadas["renovou"] = False
mod.ler_token_id = lambda pat: (mod.hash_token("token-ANTIGO-do-env"), 1.0, 200)
rcg = mod.main([])
checar("guarda: token_id confere com o env → renova", rcg == 0 and _chamadas["renovou"] is True, rcg)

_chamadas["renovou"] = False
mod.ler_token_id = lambda pat: (None, None, 200)
rcg = mod.main([])
checar("guarda: sem token_id no cofre → fail-open e renova", rcg == 0 and _chamadas["renovou"] is True, rcg)

# atualizar_cofare_git grava o token_id (compromisso; nunca o valor)
with tempfile.TemporaryDirectory() as tdg:
    import base64 as _b64g, json as _jg
    falso = {"threads": {"user_id": "OLD"}}
    payload = {"content": _b64g.b64encode(_jg.dumps(falso).encode()).decode(),
               "sha": "shaxg"}
    capturado = {}
    _http_g, _put_g = mod._http, mod._put_json
    mod._http = lambda url, headers=None, timeout=30: (payload, 200)
    mod._put_json = lambda url, body, hdr: (capturado.update(body) or 200, {})
    okv = real_atualizar("UID-G", "pat", token_id="compromisso16hex")
    escrito = _jg.loads(_b64g.b64decode(capturado["content"]))
    mod._http, mod._put_json = _http_g, _put_g
    checar("cofre: token_id gravado quando informado",
           okv is True and escrito["threads"].get("token_id") == "compromisso16hex")
    checar("cofre: nenhum valor de token versionado (só o compromisso)",
           "token" not in escrito["threads"] and "refresh_token" not in escrito["threads"])

# restaura o stub padrão do fluxo
mod.ler_token_id = lambda pat: (None, None, 200)
os.environ["THREADS_TOKEN"] = "ANTIGO"

# ============ Cenários explícitos da ordem do dono (09/12) ============
# Tudo offline (fakes): nunca se arrisca o token REAL nestes caminhos.
import json as _jc, time as _tc
json = _jc

# --- C1: cópia local INVALIDADA depois de renovação remota ---
# Remoto (cron/manual) já gravou T_novo (token_id no cofre, agora há pouco);
# o env/local ainda tem T_velho. A guarda deve ADIAR sem tocar em nada.
_td1 = tempfile.mkdtemp()
_pth1 = pathlib.Path(_td1) / ".threads.json"
_pth1.write_text(json.dumps({"token": "T-velho-invalidado", "user_id": "777"}),
                 encoding="utf-8")
mod.PTH_THREADS_LOCAL = _pth1
antes = _pth1.read_text(encoding="utf-8")
_grav = []
mod.publicar_secret = lambda r, n, v, g: _grav.append((r, n)) or True
mod.atualizar_cofare_git = lambda u, g, token_id=None: _grav.append(("cofre",)) or True
mod.renovar = lambda t: _grav.append(("renovou", t)) or ("T-nunca", 200)
mod.idade_ok = lambda t: True
mod.provar = lambda t: True
mod.restante_dias = lambda t: 60.0
mod.salvar_local = lambda n, u: _grav.append(("local",)) or (True, True)
os.environ["THREADS_TOKEN"] = "T-velho-invalidado"
os.environ["THREADS_USER_ID"] = "777"
_tid_remoto = mod.hash_token("T-novo-remoto")
mod.ler_token_id = lambda p: (_tid_remoto, 1.0, 200)   # remoto gravou há1h
rc1c = mod.main([])
checar("C1: local invalidado + remoto recente → adiada rc0", rc1c == 0, rc1c)
checar("C1: NADA foi gravado (sem renovar/secret/local/cofre)", _grav == [], _grav)
checar("C1: cópia local intacta (valor velho não foi sobrescrito)",
       _pth1.read_text(encoding="utf-8") == antes)

# C1b: mesmo local invalidado, mas remoto antigo (>6h) → tenta renovar e a
# Meta REJEITA o token morto → run vermelho e, de novo, NADA é gravado.
_grav.clear()
mod.ler_token_id = lambda p: (_tid_remoto, 30.0, 200)
mod.renovar = lambda t: _grav.append(("renovou", t)) or (None, 400)
rc1b = mod.main([])
checar("C1b: remoto antigo → tenta renovar; Meta rejeita → rc1", rc1b == 1, rc1b)
checar("C1b: falha da Meta não grava nada (válida preservada, morta não volta)",
       not any(isinstance(x, tuple) and x[0] in ("secret", "local", "cofre")
               for x in _grav)
       and _pth1.read_text(encoding="utf-8") == antes, _grav)
# o registro ("renovou", env) é só ENTRADA da chamada; nenhuma SAÍDA (secret/
# local/cofre) existe — o valor obsoleto jamais chega a ser gravado

# --- C2: job com secret obsoleto "esperando" a trava ---
# (a) espera real é limitada: com LOCK_ESPERA_S=0 e trava alheia, o job
#     desiste e falha — nunca fica6h esperando para usar o secret velho.
_grav.clear()   # só o cenário C2 conta agora
_lock_estado = {"lock": {"quem": "outro", "expira_em": int(_tc.time() + 9999)},
                "puts": [], "deletes": []}
import base64 as _b64c2


def _http_c2(url, headers=None, timeout=30):
    if url == mod.LOCK_URL and _lock_estado["lock"]:
        return {"content": _b64c2.b64encode(
            json.dumps(_lock_estado["lock"]).encode()).decode(),
            "sha": "s-c2"}, 200
    return {}, 404


def _put_c2(url, obj, headers, timeout=30):
    _lock_estado["puts"].append(True)
    return 201, {}


_http_r, _put_r = mod._http, mod._put_json
mod._http = _http_c2
mod._put_json = _put_c2
os.environ["LOCK_ESPERA_S"] = "0"
mod.adquirir_lock, mod.liberar_lock = _adq_real, _lib_real
rc2 = mod.main([])
checar("C2: trava alheia + espera esgotada → rc1 (job NÃO espera6h)",
       rc2 == 1, rc2)
checar("C2: nada gravado no caminho de espera esgotada", _grav == [], _grav)
mod._http, mod._put_json = _http_r, _put_r
os.environ.pop("LOCK_ESPERA_S", None)

# (b) env obsoleto com cofre DESATUALIZADO (>6h, janela off): renova — e o
#     que sai é sempre token NOVO da Meta, nunca o valor obsoleto do env.
_grav.clear()
mod.ler_token_id = lambda p: (_tid_remoto, 30.0, 200)
mod.renovar = lambda t: _grav.append(("renovou",)) or ("T-saiu-da-Meta", 200)
rc2b = mod.main([])
checar("C2b: janela off → renova e grava só saída nova da Meta",
       rc2b == 0 and ("renovou",) in _grav
       and not any(isinstance(x, tuple) and len(x) == 2 and x[1] == "T-velho-invalidado"
                   for x in _grav), _grav)
checar("C2b: contrato timeout5min < TTL600s (job não expira a própria trava)",
       mod.LOCK_TTL_S == 600 and "timeout-minutes: 5" in
       (RAIZ / ".github" / "workflows" / "refresh-threads.yml").read_text(encoding="utf-8"))

# --- C3: atualização PARCIAL de secrets (site ok, chat falha) ---
_grav.clear()
mod.ler_token_id = lambda p: (None, None, 200)
mod.renovar = lambda t: ("T-novo-parcial", 200)
mod.publicar_secret = lambda r, n, v, g: _grav.append((r, n)) or (n != "THREADS_TOKEN" or r != "reboclbrank-max/chat")
mod.atualizar_cofare_git = lambda u, g, token_id=None: _grav.append(("cofre", token_id)) or True
rc3 = mod.main([])
checar("C3: falha parcial → rc1 (run vermelho/alerta)", rc3 == 1, rc3)
checar("C3: cofre NÃO recebe token_id com falha parcial (reparo não é adiado)",
       not any(isinstance(x, tuple) and x[0] == "cofre" for x in _grav), _grav)
checar("C3: os secrets que falharam ficam registrados para o alerta",
       ("reboclbrank-max/chat", "THREADS_TOKEN") in _grav, _grav)

# restaura fakes de fluxo
mod.publicar_secret = lambda repo, nome, valor, ghpat: True
mod.atualizar_cofare_git = lambda uid, pat, token_id=None: True
mod.renovar = lambda tok: ("NOVOTOKEN" + "y" * 20, 200)
mod.ler_token_id = lambda pat: (None, None, 200)
os.environ["THREADS_TOKEN"] = "ANTIGO"
mod.PTH_THREADS_LOCAL = pathlib.Path("/home/user/tools/.threads.json")

# --- Trava de renovação: concorrência manual × automático (fakes de API) ---
import base64 as _b64l, json, os, time as _timel

mod.adquirir_lock, mod.liberar_lock = _adq_real, _lib_real
mod.minha_trava = _mt_real  # seção de trava: checagem real com os fakes abaixo
mod.estender_trava = _est_real
_lock_estado = {"lock": None, "puts": [], "deletes": []}
_http_real, _put_real = mod._http, mod._put_json
_urlopen_real = mod.urllib.request.urlopen


def _fake_http_lock(url, headers=None, timeout=30):
    if url == mod.LOCK_URL:
        if _lock_estado["lock"] is None:
            return {}, 404
        conteudo = _b64l.b64encode(
            json.dumps(_lock_estado["lock"]).encode()).decode()
        return {"content": conteudo, "sha": "sha-lock-1"}, 200
    return {}, 0


def _fake_put_lock(url, obj, headers, timeout=30):
    if url == mod.LOCK_URL:
        # content chega base64 (formato contents API) — decodifica igual ao real
        corpo = json.loads(_b64l.b64decode(obj["content"]).decode())
        _lock_estado["puts"].append(corpo)
        _lock_estado["lock"] = corpo
        return 201, {}
    return 0, {}


def _fake_urlopen_lock(req, timeout=30):
    class _R:
        status = 204
        def read(self):
            return b""
    if req.get_method() == "DELETE" and req.full_url == mod.LOCK_URL:
        _lock_estado["deletes"].append(True)
        _lock_estado["lock"] = None
        return _R()
    raise AssertionError("rede inesperada no teste de lock")


mod._http = _fake_http_lock
mod._put_json = _fake_put_lock
mod.urllib.request.urlopen = _fake_urlopen_lock
os.environ["LOCK_ESPERA_S"] = "0"   # nenhum teste espera de verdade
_hdr = mod._hdr_lock("ghpat-fake")

# --- C4: TTL da trava expira enquanto o escritor A ainda trabalha ---
# B toma a trava vencida; A, ao terminar, NÃO consegue liberar (não é dono)
# e a trava de B permanece intacta.
_lock_estado["lock"] = {"quem": "escritor-A",
                        "expira_em": int(_timel.time() - 1)}
_lock_estado["puts"] = []
_lock_estado["deletes"] = []
ok_a = mod.adquirir_lock("escritor-B", _hdr)          # B toma a vencida
ok_lib = mod.liberar_lock(_hdr, "escritor-A")         # A termina e tenta liberar
checar("C4: TTL vencido → outro escritor toma a trava", ok_a is True
       and _lock_estado["lock"]["quem"] == "escritor-B")
checar("C4: escritor A (dono antigo) NÃO libera a trava de B",
       ok_lib is False and _lock_estado["deletes"] == [])
checar("C4: trava de B intacta após a tentativa de A",
       _lock_estado["lock"]["quem"] == "escritor-B")
# limpa
mod.liberar_lock(_hdr, "escritor-B")
checar("C4: B libera a própria trava no fim", _lock_estado["lock"] is None)

ok = mod.adquirir_lock("refresh-threads", _hdr)
checar("lock: adquire quando livre", ok is True)
checar("lock: registrado o dono", _lock_estado["lock"]["quem"] == "refresh-threads")
checar("lock: expira_em ~600s no futuro (TTL cobre o timeout do job)",
       540 <= _lock_estado["lock"]["expira_em"] - _timel.time() <= 620)

_lock_estado["lock"] = {"quem": "outro-escritor",
                        "expira_em": int(_timel.time() + 300)}
_lock_estado["puts"] = []
ok = mod.adquirir_lock("threads-trocar", _hdr)
checar("lock: não adquire trava alheia vigente", ok is False)
checar("lock: não sobrescreveu a trava dos outros", _lock_estado["puts"] == [])

_lock_estado["lock"] = {"quem": "outro-escritor",
                        "expira_em": int(_timel.time() - 1)}
_lock_estado["puts"] = []
ok = mod.adquirir_lock("refresh-threads", _hdr)
checar("lock: toma trava expirada", ok is True)
checar("lock: nova trava é nossa", _lock_estado["lock"]["quem"] == "refresh-threads")

_lock_estado["deletes"] = []
ok = mod.liberar_lock(_hdr, "nao-sou-eu")
checar("lock: não libera a trava dos outros", ok is False)
checar("lock: sem DELETE quando não é dono", _lock_estado["deletes"] == [])
ok = mod.liberar_lock(_hdr, "refresh-threads")
checar("lock: dono libera", ok is True and _lock_estado["deletes"] == [True])
checar("lock: liberada (livre de novo)", _lock_estado["lock"] is None)

# portas usadas pelos passos do workflow
checar("lock: --adquirir-lock só adquire (rc0)",
       mod.main(["--adquirir-lock"]) == 0 and _lock_estado["lock"] is not None)
checar("lock: --liberar-lock libera",
       mod.main(["--liberar-lock"]) == 0 and _lock_estado["lock"] is None)

# --- C5: escrita tardia — a trava vence DURANTE a renovação (ordem10/12) ---
# Prova a proteção contra ESCRITA (secrets/metadados), não só contra
# liberação indevida: processo vencido não grava nada.
_lock_estado["lock"] = None   # main adquire sozinho (fluxo real)
os.environ["GHPAT"] = "ghp_falso"
_vistos5 = {"secrets": [], "cofare": 0, "local": 0}
_idade_r, _ren_r, _prov_r = mod.idade_ok, mod.renovar, mod.provar
_sal_r, _pub_r, _cof_r = (mod.salvar_local, mod.publicar_secret,
                          mod.atualizar_cofare_git)
mod.idade_ok = lambda t: True


def _ren_c5(t):
    # Meta lenta: enquanto renova, a trava expira e B assume
    _lock_estado["lock"] = {"quem": "escritor-B",
                            "expira_em": int(_timel.time()) + 300}
    return "t-novo", 200


mod.renovar = _ren_c5
mod.provar = lambda t: True
mod.restante_dias = lambda t: 60.0
mod.salvar_local = (lambda n, u: _vistos5.__setitem__(
    "local", _vistos5["local"] + 1) or (True, True))
mod.publicar_secret = (lambda r, n, v, g: _vistos5["secrets"].append(
    f"{r}/{n}") or True)
mod.atualizar_cofare_git = (lambda u, p, token_id=None: _vistos5.__setitem__(
    "cofare", _vistos5["cofare"] + 1) or True)
rc5 = mod.main([])
checar("C5: trava perdida durante a renovação → rc1", rc5 == 1, rc5)
checar("C5: NENHUM secret gravado (escrita tardia bloqueada)",
       _vistos5["secrets"] == [], _vistos5)
checar("C5: NENHUM metadado no cofre (token_id não escrito)",
       _vistos5["cofare"] == 0, _vistos5)
checar("C5: cópia local também não escrita", _vistos5["local"] == 0, _vistos5)
checar("C5: trava de B intacta (A não liberou nem sobrescreveu)",
       bool(_lock_estado["lock"]) and _lock_estado["lock"]["quem"] == "escritor-B")

# C5b: a trava vence ENTRE secrets e cofre → secrets saem, cofre NÃO
mod.liberar_lock(_hdr, "escritor-B")
_lock_estado["lock"] = None   # main adquire sozinho de novo
_vistos5b = {"secrets": [], "cofare": 0}


def _pub_c5b(r, n, v, g):
    _vistos5b["secrets"].append(f"{r}/{n}")
    # a trava vence DURANTE o PUT do primeiro secret (em voo: o PUT já foi
    # feito — limite declarado da API, que não aceita condição) — os
    # próximos têm de ser bloqueados pela checagem POR escrita
    _lock_estado["lock"] = {"quem": "escritor-B",
                            "expira_em": int(_timel.time()) + 300}
    return True


mod.renovar = lambda t: ("t-novo", 200)
mod.publicar_secret = _pub_c5b
mod.atualizar_cofare_git = (lambda u, p, token_id=None: _vistos5b.__setitem__(
    "cofare", 1) or True)
rc5b = mod.main([])
checar("C5b: cofre bloqueado quando a trava vence no meio dos secrets",
       rc5b == 1 and _vistos5b["cofare"] == 0, (rc5b, _vistos5b))
checar("C5b: checagem POR escrita — só o PUT em voo completa; os demais "
       "secrets são bloqueados (limite: API não aceita condição)",
       len(_vistos5b["secrets"]) == 1, _vistos5b)
# C8: heartbeat — a extensão RENOVA o TTL antes da escrita (janela = PUT)
_lock_estado["lock"] = {"quem": "refresh-threads",
                        "expira_em": int(_timel.time()) + 30}  # perto de vencer
_antes = _lock_estado["lock"]["expira_em"]
ok_ext = mod.estender_trava(_hdr, "refresh-threads")
_depois = _lock_estado["lock"]["expira_em"]
checar("C8: extensão renova o TTL (+600s) quando a trava é nossa",
       ok_ext is True and _depois - _antes >= 540, (ok_ext, _antes, _depois))
_lock_estado["lock"] = {"quem": "escritor-B",
                        "expira_em": int(_timel.time()) + 300}
checar("C8: extensão recusa trava alheia (sem escrever)",
       mod.estender_trava(_hdr, "refresh-threads") is False
       and _lock_estado["lock"]["quem"] == "escritor-B")
_lock_estado["lock"] = {"quem": "refresh-threads",
                        "expira_em": int(_timel.time()) - 1}
checar("C8: extensão recusa trava EXPIRADA (não reescreve estado vencido)",
       mod.estender_trava(_hdr, "refresh-threads") is False)

# restaura: trava e funções (a seção seguinte re-patcha o que precisa)
mod.liberar_lock(_hdr, "escritor-B")
_lock_estado["lock"] = None
mod.idade_ok, mod.renovar, mod.provar = _idade_r, _ren_r, _prov_r
mod.salvar_local, mod.publicar_secret, mod.atualizar_cofare_git = _sal_r, _pub_r, _cof_r

# --- recuperação da cópia local: sem env, token vem do arquivo local ---
mod.adquirir_lock = lambda *a, **k: True   # fluxo do main sem rede real
mod.liberar_lock = lambda *a, **k: True
mod.minha_trava = lambda *a, **k: True
mod.estender_trava = lambda *a, **k: True
_td = tempfile.mkdtemp()
_pth_local = pathlib.Path(_td) / ".threads.json"
_pth_local.write_text(json.dumps(
    {"token": "t-local-fake", "user_id": "777"}), encoding="utf-8")
mod.PTH_THREADS_LOCAL = _pth_local
os.environ.pop("THREADS_TOKEN", None)
os.environ.pop("THREADS_USER_ID", None)
os.environ["GHPAT"] = "ghp_falso"
_visto = {}
mod.idade_ok = lambda tok: True
mod.renovar = lambda tok: _visto.__setitem__("renovar", tok) or ("t-novo", 200)
mod.provar = lambda tok: True
mod.restante_dias = lambda tok: 60.0
mod.salvar_local = lambda novo, uid: _visto.__setitem__("uid", uid) or (True, True)
mod.publicar_secret = lambda repo, nome, valor, ghpat: True
mod.atualizar_cofare_git = lambda uid, pat, token_id=None: True
rc = mod.main([])
checar("recuperacao local: renovou a partir do ARQUIVO local (sem env)",
       _visto.get("renovar") == "t-local-fake", _visto)
checar("recuperacao local: user_id do arquivo usado na cópia",
       _visto.get("uid") == "777", _visto)
checar("recuperacao local: main completo rc0", rc == 0, rc)
# restaura o que os testes anteriores usavam
mod.PTH_THREADS_LOCAL = pathlib.Path("/home/user/tools/.threads.json")
os.environ["THREADS_TOKEN"] = "ANTIGO"
os.environ["THREADS_USER_ID"] = "UID"
os.environ["GHPAT"] = "ghp_falso"
mod._http, mod._put_json = _http_real, _put_real
mod.urllib.request.urlopen = _urlopen_real
mod.adquirir_lock, mod.liberar_lock = _adq_real, _lib_real
mod.minha_trava = _mt_real
mod.estender_trava = _est_real
os.environ.pop("LOCK_ESPERA_S", None)

# --- workflow agendado + alerta ---
wf = (RAIZ / ".github" / "workflows" / "refresh-threads.yml")
checar("workflow refresh-threads.yml existe", wf.exists())
if wf.exists():
    t = wf.read_text(encoding="utf-8")
    checar("workflow tem timeout-minutes", "timeout-minutes" in t)
    checar("workflow tem concurrency com grupo", "concurrency:" in t and "group: refresh-threads" in t)
    checar("workflow agenda de3 em3 dias e aceita dispatch",
           "cron:" in t and "workflow_dispatch" in t)
    checar("workflow usa actions com SHA fixo", "@fbc6f399" in t and "@a26af69" in t)
    checar("workflow não tem segredo em texto claro",
           "${{ secrets.THREADS_TOKEN }}" in t and "NTFY_TOPIC: ${{ secrets.NTFY_TOPIC }}" in t)
    checar("workflow publica alerta ntfy em if: failure()", "if: failure()" in t and "ntfy.sh" in t)
    checar("workflow adquire a trava num passo ANTES de renovar",
           t.find("--adquirir-lock") < t.find("refresh-threads.py --porta-aberta")
           and "--adquirir-lock" in t)
    checar("workflow renova com --porta-aberta (trava já adquirida)",
           "refresh-threads.py --porta-aberta" in t)
    checar("workflow libera a trava em if: always() (mesmo com falha no meio)",
           "--liberar-lock" in t and t.count("if: always()") >= 1)
    checar("input de teste vai por env, não no shell",
           "FORCAR_FALHA: ${{" in t and "inputs.teste_alerta" in t)
    checar("cron na sintaxe */3 (dia do mês)", "cron: '17 4 */3 * *'" in t)

# --- registro na barreira de PR ---
barreira = (RAIZ / ".github" / "workflows" / "barreira-offline.yml").read_text(encoding="utf-8")
checar("teste registrado na barreira de PR", "testes-refresh-threads.py" in barreira)


# --- C9: escritor SUSPENSO além do TTL acorda e NÃO escreve (13/12) ---
_lock_estado["lock"] = None
os.environ["GHPAT"] = "ghp_falso"
_idade_r9, _ren_r9, _prov_r9 = mod.idade_ok, mod.renovar, mod.provar
_sal_r9, _pub_r9, _cof_r9 = (mod.salvar_local, mod.publicar_secret,
                             mod.atualizar_cofare_git)
mod.idade_ok = lambda t: True


def _ren_c9(t):
    # a suspensão dura mais que o TTL: ao acordar, a trava EXPIRA (nossa)
    _lock_estado["lock"] = {"quem": "refresh-threads",
                            "expira_em": int(_timel.time()) - 5}
    return "t-novo", 200


mod.renovar = _ren_c9
mod.provar = lambda t: True
mod.restante_dias = lambda t: 60.0
_v9 = {"secrets": [], "cofare": 0, "local": 0}
mod.salvar_local = (lambda n, u: _v9.__setitem__("local", _v9["local"] + 1)
                    or (True, True))
mod.publicar_secret = (lambda r, n, v, g: _v9["secrets"].append(f"{r}/{n}")
                       or True)
mod.atualizar_cofare_git = (lambda u, p_, token_id=None: _v9.__setitem__(
    "cofare", _v9["cofare"] + 1) or True)
rc9 = mod.main([])
checar("C9: suspenso além do TTL → rc1 ao acordar", rc9 == 1, rc9)
checar("C9: sem escrita de secrets/cofre/local após acordar",
       _v9["secrets"] == [] and _v9["cofare"] == 0 and _v9["local"] == 0, _v9)
mod.idade_ok, mod.renovar, mod.provar = _idade_r9, _ren_r9, _prov_r9
mod.salvar_local, mod.publicar_secret, mod.atualizar_cofare_git = (
    _sal_r9, _pub_r9, _cof_r9)

# --- auto-reparo do644 (mecanismo: snapshot recria os arquivos) ---
import tempfile as _tfp
_p = pathlib.Path(_tfp.mkdtemp()) / ".token-github"
_p.write_text("pat-de-teste")
_p.chmod(0o644)
_pth_real9 = mod.PTH_GHPAT_LOCAL
mod.PTH_GHPAT_LOCAL = _p
mod._ler_pat_local = _ler_pat_real  # restaura a real só neste teste
mod._ler_pat_local()
mod._ler_pat_local = lambda: ""
checar("auto-reparo: ler_pat devolve .token-github para600",
       (_p.stat().st_mode & 0o777) == 0o600, oct(_p.stat().st_mode & 0o777))
mod.PTH_GHPAT_LOCAL = _pth_real9

# --- timeouts são limites efetivos da operação inteira (contrato) ---
_src9 = (pathlib.Path(RAIZ) / "tools" / "refresh-threads.py").read_text(
    encoding="utf-8")
checar("publicar_secret usa subprocess COM timeout (limite efetivo)",
       "timeout=60" in _src9 and "subprocess.run" in _src9)
checar("_http e _put_json têm timeout de rede (resposta da API limitada)",
       _src9.count("timeout=30") >= 2)
checar("TTL600 cobre com folga o pior caso de uma operação (60s)",
       mod.LOCK_TTL_S >= 600 and mod.LOCK_TTL_S > 60)

falhas = [n for n, ok in resultados if not ok]
print(f"\n{len(resultados) - len(falhas)}/{len(resultados)} checks passaram")
sys.exit(1 if falhas else 0)
