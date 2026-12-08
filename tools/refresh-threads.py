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
import pathlib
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
    """refresh_access_token — spec oficial: grant_type=th_refresh_token, token na query.

    (08/12/2026: `threads_access_token` devolvia 400 e o postador engolia o erro.)
    Só funciona com token longo ≥24h — ver `idade_ok` antes de cobrar renovação.
    """
    url = ("https://graph.threads.net/refresh_access_token?"
           + urllib.parse.urlencode({"grant_type": "th_refresh_token",
                                     "access_token": tok}))
    d, st = _http(url)
    novo = d.get("access_token")
    return (novo, st) if (novo and st == 200) else (None, st)


def idade_ok(tok, minimo_s=24 * 3600):
    """True = pode tentar renovar. A Meta aceitou token de MINUTOS na prática
    (run 47979805360 renovou um token recém-trocado), então a regra dos24h só
    adia quando a vida restante está curta (≤40d) — estado que não ocorre com
    cron de3 dias. Sem debug: deixa o refresh tentar (o run dizerá)."""
    q = urllib.parse.urlencode({"input_token": tok, "access_token": tok})
    d, st = _http("https://graph.threads.net/debug_token?" + q)
    if st != 200:
        return True
    dados = d.get("data") or {}
    agora = __import__("time").time()
    emitido, expira = dados.get("issued_at"), dados.get("expires_at")
    if emitido and (agora - emitido) >= minimo_s:
        return True
    if expira and (expira - agora) > 40 * 86400:
        return True  # recém-emitido e com vida folgada: renova mesmo assim (provado)
    return bool(expira and (expira - agora) > 45 * 86400)


def restante_dias(tok):
    """Dias restantes do token via debug_token; None se o debug não responde."""
    q = urllib.parse.urlencode({"input_token": tok, "access_token": tok})
    d, st = _http("https://graph.threads.net/debug_token?" + q)
    if st != 200:
        return None
    expira = (d.get("data") or {}).get("expires_at")
    if not expira:
        return None
    return (expira - __import__("time").time()) / 86400


PTH_THREADS_LOCAL = pathlib.Path("/home/user/tools/.threads.json")
PTH_COFARE_LOCAL = pathlib.Path("/home/user/.baset/ferramentas/cofare.json")


def _put_json(url, obj, headers, timeout=30):
    body = json.dumps(obj).encode()
    h = {"Content-Type": "application/json", "User-Agent": "refresh-threads"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=h, method="PUT")
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
        return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except Exception:
            return e.code, {}
    except Exception:
        return 0, {}


def atualizar_cofare_git(novo, uid, pat):
    """Grava o token novo no cofre VERSIONADO (base/ferramentas/cofare.json)
    via API — é a cópia que o git local recebe por `git pull`. Com retry no
    conflito de sha (corrida com o postador)."""
    import base64
    import datetime
    url = "https://api.github.com/repos/reboclbrank-max/base/contents/ferramentas/cofare.json"
    hdr = {"Authorization": f"Bearer {pat}", "Accept": "application/vnd.github+json"}
    for _ in range(2):
        d, st = _http(url, headers=hdr)
        if st != 200 or "content" not in d:
            return False
        try:
            c = json.loads(base64.b64decode(d["content"]))
        except Exception:
            return False
        c.setdefault("threads", {})["token"] = novo
        if uid:
            c["threads"]["user_id"] = uid
        c["threads"]["atualizado"] = datetime.datetime.now().strftime("%d/%m/%Y")
        c["threads"]["nota"] = "renovado pelo auto-refresh (refresh-threads.yml)"
        conteudo = base64.b64encode(
            (json.dumps(c, ensure_ascii=False, indent=2) + "\n").encode()).decode()
        st2, _r = _put_json(url, {"message": "threads: cofre atualizado pelo auto-refresh",
                                  "content": conteudo, "sha": d["sha"]}, hdr)
        if st2 in (200, 201):
            return True
        # 409/422 = corrida de sha: relê e tenta de novo
    return False


def salvar_local(novo, uid):
    """Sincroniza as cópias LOCAIS quando existem (o runner não tem estas
    pastas — guardas falham em silêncio lá; a fonte viva continua sendo os
    secrets). Grava .threads.json (600) e o cofre do clone local do base."""
    import datetime
    ok_arq = ok_cof = False
    pth = PTH_THREADS_LOCAL
    if pth.exists():
        dados = {"token": novo, "access_token": novo, "user_id": uid}
        antigo = {}
        try:
            antigo = json.loads(pth.read_text(encoding="utf-8"))
        except Exception:
            pass
        if antigo.get("refresh_token"):
            dados["refresh_token"] = antigo["refresh_token"]
        pth.write_text(json.dumps(dados, ensure_ascii=False, indent=2) + "\n")
        pth.chmod(0o600)
        ok_arq = True
    cof = PTH_COFARE_LOCAL
    if cof.exists():
        try:
            c = json.loads(cof.read_text(encoding="utf-8"))
            c["threads"]["token"] = novo
            c["threads"]["user_id"] = uid
            c["threads"]["atualizado"] = datetime.datetime.now().strftime("%d/%m/%Y")
            cof.write_text(json.dumps(c, ensure_ascii=False, indent=2) + "\n")
            ok_cof = True
        except Exception:
            pass
    return ok_arq, ok_cof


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

    if os.environ.get("FORCAR_FALHA") == "true":
        # Gancho só para provar o caminho de alerta (dispatch com teste_alerta).
        print("threads teste de alerta: falha forçada")
        return 1

    if so_testar:
        ok = provar(tok)
        print("threads prova:", ok)
        return 0 if ok else 1

    if not idade_ok(tok):
        # Estado raro (vida curta + token novo): adia, mas PROVA — e se a prova
        # falhar, run vermelho. Adiar NUNCA é conta como renovação bem-sucedida.
        ok = provar(tok)
        print("threads renovacao: adiada (estado raro) | prova:", ok)
        return 0 if ok else 1

    novo, st = renovar(tok)
    if not novo:
        # Falha da Meta: run vermelho (alerta) mesmo que o token ainda valha —
        # renovação quebrada tem de aparecer, não ser engolida.
        vivo = provar(tok)
        print(f"threads renovacao: False | http={st} | token ainda vale: {vivo}")
        return 1

    ghpat = os.environ.get("GHPAT", "")
    if not ghpat:
        print("threads propagacao: False | motivo: GHPAT ausente no env")
        return 1

    resultados = {}
    for repo, nome in DESTINOS:
        resultados[f"{repo.split('/')[-1]}/{nome}"] = publicar_secret(repo, nome, novo, ghpat)

    uid = os.environ.get("THREADS_USER_ID") or ""
    loc = salvar_local(novo, uid) if uid else (False, False)
    vault = atualizar_cofare_git(novo, uid, ghpat)

    ok_prova = provar(novo)
    restante = restante_dias(novo)
    print("threads renovacao: True")
    for k, v in resultados.items():
        print(f"threads secret {k}:", v)
    print("threads copia local (arquivo, cofre):", loc[0], loc[1])
    print("threads cofre git (base):", vault)
    print("threads prova do novo:", ok_prova)
    if restante is not None:
        print("threads restante_dias:", round(restante, 1))
        if restante < 20:
            print("threads ALERTA: vencimento proximo (<20d) apos renovacao")
            return 1
    return 0 if (ok_prova and all(resultados.values()) and vault) else 1


if __name__ == "__main__":
    sys.exit(main())
