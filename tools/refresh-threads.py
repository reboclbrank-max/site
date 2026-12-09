#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Renova o token do Threads (60 dias) antes do vencimento e propaga para os três secrets.

POR QUE EXISTE (08/12/2026): o postador já renovava após cada post, mas gravava SÓ no cofare —
o secret THREADS_TOKEN (que o env prioriza) ficava parado até o token original vencer no dia 60
(medido: expirou em 22/11/2026). Este é o refresh de segurança: roda agendado mesmo sem posts,
chama refresh_access_token e grava o valor NOVO em site, chat e agente.

Uso:
  python3 tools/refresh-threads.py              # renova + propaga + prova (adquire e libera a trava)
  python3 tools/refresh-threads.py --so-testar  # só prova o token atual (sem renovar)
  python3 tools/refresh-threads.py --adquirir-lock   # só a trava: espera outro escritor liberar (passo do workflow)
  python3 tools/refresh-threads.py --liberar-lock    # libera a trava (passo if: always())
  python3 tools/refresh-threads.py --porta-aberta    # trava já adquirida pelo passo anterior

Recuperação da cópia local (08/12): se THREADS_TOKEN/GHPAT não vierem do env,
o script lê /home/user/tools/.threads.json e /home/user/tools/.token-github
(locais,600) — no runner esses caminhos não existem e nada muda. Assim o dono
recupera a cópia local renovando a partir dela mesma: python3 tools/refresh-threads.py.

Trava (08/12): escritores cooperativos (este script e threads-trocar.py) disputam
ferramentas/renovacao.lock no base com TTL — serializa manual×automático. O workflow
adquire a trava num passo ANTES do passo de renovação para que o env THREADS_TOKEN
seja resolvido depois da espera (nunca com valor obsoleto capturado no início do job).
Quem não coopera (processo de origem não comprovada) continua fora do protocolo —
a trava não promete exclusividade contra não-cooperadores.

Nenhum valor é impresso: só booleanos e códigos de status.
"""
import hashlib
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

# Trava de renovação (arquivo no base; TTL cobre o timeout-minutes:5 do workflow)
LOCK_URL = "https://api.github.com/repos/reboclbrank-max/base/contents/ferramentas/renovacao.lock"
LOCK_TTL_S = 600
PTH_GHPAT_LOCAL = pathlib.Path("/home/user/tools/.token-github")


def _ler_pat_local():
    """PAT local (600) como fallback fora do runner; nunca é impresso.
    Auto-reparo: o restore de snapshot do workspace recria arquivos com o
    modo padrão (644 — medido em09/12, Birth=Modify=11:20); cada leitura
    devolve o arquivo para600."""
    try:
        if PTH_GHPAT_LOCAL.exists():
            try:
                os.chmod(PTH_GHPAT_LOCAL, 0o600)
            except OSError:
                pass
            return PTH_GHPAT_LOCAL.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    return ""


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


def ler_token_id(pat):
    """(token_id|None, horas_desde_atualizado|None, http) do cofre metadata.
    token_id = prefixo do SHA256 do token vigente (compromisso, não o valor).
    None/None = ilegível → quem chama decide (fail-open documentado)."""
    import base64
    import datetime
    url = ("https://api.github.com/repos/reboclbrank-max/base/"
           "contents/ferramentas/cofare.json")
    hdr = {"Authorization": f"Bearer {pat}", "Accept": "application/vnd.github+json"}
    d, st = _http(url, headers=hdr)
    if st != 200 or not d.get("content"):
        return None, None, st
    try:
        c = json.loads(base64.b64decode(d["content"]))
        th = c.get("threads", {})
        tid = th.get("token_id")
        # `atualizado_em` (ISO com hora) é a fonte desde09/12: a janela de6h
        # precisa da HORA da escrita — `atualizado` (só data) daria meia-noite
        # e a janela dispararia fora de hora. Fallback = data (impreciso).
        if th.get("atualizado_em"):
            quando = datetime.datetime.fromisoformat(th["atualizado_em"])
            if quando.tzinfo is None:
                quando = quando.replace(tzinfo=datetime.timezone.utc)
            agora = datetime.datetime.now(datetime.timezone.utc)
        else:
            quando = datetime.datetime.strptime(
                th["atualizado"], "%d/%m/%Y").replace(
                tzinfo=datetime.timezone.utc)
            agora = datetime.datetime.now(datetime.timezone.utc)
    except Exception:
        return None, None, st
    horas = (agora - quando).total_seconds() / 3600.0
    return tid, horas, st


def hash_token(tok):
    """Prefixo16 hex do SHA256 do token — compromisso comparável, não o valor."""
    return hashlib.sha256(tok.encode()).hexdigest()[:16]


def atualizar_cofare_git(uid, pat, token_id=None):
    """Metadados do cofre VERSIONADO — SEM token. O valor vive só nos Actions
    secrets: versionar segredo no git é proibido (ordem de segurança 08/12).
    Atualiza user_id/atualizado/nota (+ token_id quando informado);
    falha = run vermelho. Retry de sha."""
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
        th = c.setdefault("threads", {})
        th.pop("token", None)            # nunca versionar valor
        th.pop("refresh_token", None)    # idem
        if uid:
            th["user_id"] = uid
        if token_id:
            th["token_id"] = token_id    # compromisso do token vigente (não o valor)
        th["atualizado"] = datetime.datetime.now().strftime("%d/%m/%Y")
        # hora exata da escrita: a janela anti-obsolescência usa ESTE campo
        th["atualizado_em"] = datetime.datetime.now(
            datetime.timezone.utc).isoformat(timespec="seconds")
        th["nota"] = "metadados; token vive nos Actions secrets (nao versionar)"
        conteudo = base64.b64encode(
            (json.dumps(c, ensure_ascii=False, indent=2) + "\n").encode()).decode()
        st2, _r = _put_json(url, {"message": "threads: cofre sem token (metadados do auto-refresh)",
                                  "content": conteudo, "sha": d["sha"]}, hdr)
        if st2 in (200, 201):
            return True
    return False


def salvar_local(novo, uid):
    """Sincroniza as cópias LOCAIS quando existem (o runner não tem estas
    pastas — guardas falham em silêncio lá; a fonte viva continua sendo os
    secrets). Grava .threads.json (600); o cofre local fica INTocado (sem token)."""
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
    # cofre local NÃO recebe token (não versionar; metadados só via API do git)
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
            ["gh", "secret", "set", nome, "-R", repo],
            input=valor, text=True,
            env={**os.environ, "GH_TOKEN": ghpat, "GH_PROMPT_DISABLED": "1"},
            capture_output=True, timeout=60)
        return r.returncode == 0
    except Exception:
        return False


def _hdr_lock(ghpat):
    return {"Authorization": f"Bearer {ghpat}",
            "Accept": "application/vnd.github+json"}


def _lock_ler(hdr):
    """(conteudo_dict_ou_None, sha_ou_None) — nunca imprime o corpo."""
    d, st = _http(LOCK_URL, headers=hdr)
    if st == 200 and isinstance(d, dict) and d.get("content") is not None:
        try:
            import base64
            txt = base64.b64decode(d["content"]).decode()
            return json.loads(txt), d.get("sha")
        except Exception:
            # Corrompido: trata como expirado (toma) em vez de travar o caminho
            return {"quem": "?", "expira_em": 0}, d.get("sha")
    return None, None


def adquirir_lock(quem, hdr, espera_s=180):
    """Trava cooperativa no base (renovacao.lock, TTL=LOCK_TTL_S): espera o
    escritor atual liberar/expirar. True = trava na mão. Não promete
    exclusividade contra processos que não cooperam com o protocolo."""
    import base64
    import datetime
    import time
    espera = float(os.environ.get("LOCK_ESPERA_S", espera_s))
    fim = time.time() + espera
    while True:
        atual, sha = _lock_ler(hdr)
        agora = time.time()
        expira = float((atual or {}).get("expira_em", 0) or 0)
        if expira > agora:
            if agora >= fim:
                return False
            time.sleep(10)
            continue
        conteudo = {
            "quem": quem,
            "desde": datetime.datetime.now(datetime.timezone.utc)
            .isoformat(timespec="seconds"),
            "expira_em": int(agora + LOCK_TTL_S),
        }
        corpo = {
            "message": f"renovacao: lock ({quem})",
            "content": base64.b64encode(json.dumps(conteudo).encode()).decode(),
        }
        if sha:
            corpo["sha"] = sha
        st, _r = _put_json(LOCK_URL, corpo, hdr)
        if st in (200, 201):
            return True
        if st in (401, 403, 0) or agora >= fim:
            return False  # sem permissão/rede, ou perdeu a corrida até o limite
        time.sleep(5)


def minha_trava(hdr, quem):
    """True só se a trava atual é MINHA e ainda não expirou."""
    atual, _sha = _lock_ler(hdr)
    if not atual:
        return False
    import time as _t
    return (atual.get("quem") == quem
            and float(atual.get("expira_em") or 0) > _t.time())


def estender_trava(hdr, quem):
    """Heartbeat antes de CADA escrita: se a trava ainda é minha, estende o
    TTL para +LOCK_TTL_S (600s) e devolve True. Assim a janela entre a
    checagem e o PUT é limitada à duração do próprio PUT (timeout ≤30–60s),
    muito menor que o TTL renovado — outro escritor cooperativo não toma a
    trava durante o PUT. Se a trava não é minha/expirou OU a extensão falha
    (rede/409), devolve False e NÃO se escreve. Limite residual declarado:
    escritor NÃO-cooperativo (ignora o protocolo) não é impedível aqui."""
    import base64 as _b64
    import time as _t
    atual, sha = _lock_ler(hdr)
    if not atual or atual.get("quem") != quem or not sha:
        return False
    if float(atual.get("expira_em") or 0) <= _t.time():
        return False  # vencida: pode já ser de outro; não escreve
    conteudo = dict(atual, expira_em=int(_t.time() + LOCK_TTL_S))
    corpo = {
        "message": f"renovacao: lock ({quem})",
        "content": _b64.b64encode(json.dumps(conteudo).encode()).decode(),
        "sha": sha,
    }
    st, _r = _put_json(LOCK_URL, corpo, hdr)
    return st in (200, 201)


def liberar_lock(hdr, quem):
    """Libera só o lock de QUEM é o dono atual (DELETE com sha)."""
    import json as _j
    atual, sha = _lock_ler(hdr)
    if not atual:
        return True  # nada a liberar
    if atual.get("quem") != quem:
        return False  # não apagamos a trava dos outros
    if not sha:
        return False
    corpo = _j.dumps({"message": f"renovacao: unlock ({quem})", "sha": sha})
    req = urllib.request.Request(
        LOCK_URL, data=corpo.encode(),
        headers={"Authorization": hdr.get("Authorization", ""),
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json"},
        method="DELETE")
    try:
        urllib.request.urlopen(req, timeout=30).read()
        return True
    except urllib.error.HTTPError as e:
        return e.code in (200, 204, 404)
    except Exception:
        return False


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    so_testar = "--so-testar" in argv
    porta_aberta = "--porta-aberta" in argv
    ghpat = os.environ.get("GHPAT", "") or _ler_pat_local()

    # Portas da trava ANTES da exigência de THREADS_TOKEN: os passos
    # --adquirir-lock/--liberar-lock do workflow não têm (nem precisam) do
    # token do Threads — só do GHPAT.
    if "--adquirir-lock" in argv:
        ok = adquirir_lock("refresh-threads", _hdr_lock(ghpat))
        print("threads lock (adquirir):", ok)
        return 0 if ok else 1

    if "--liberar-lock" in argv:
        ok = liberar_lock(_hdr_lock(ghpat), "refresh-threads")
        print("threads lock (liberar):", ok)
        return 0 if ok else 1

    # Recuperação da cópia local: sem env (dono rodando aqui), o token sai do
    # arquivo local — é assim que a cópia local volta a valer após o cron.
    tok = os.environ.get("THREADS_TOKEN", "")
    uid = os.environ.get("THREADS_USER_ID") or ""
    if not tok and PTH_THREADS_LOCAL.exists():
        try:
            loc = json.loads(PTH_THREADS_LOCAL.read_text(encoding="utf-8"))
            tok = loc.get("token") or loc.get("access_token") or ""
            uid = uid or loc.get("user_id") or ""
        except Exception:
            tok = ""
    if not tok:
        print("threads: False | motivo: THREADS_TOKEN ausente no env e sem cópia local")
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

    if not ghpat:
        print("threads propagacao: False | motivo: GHPAT ausente no env e sem cópia local")
        return 1

    # Trava ANTES de renovar/gravar: serializa este escritor com o
    # threads-trocar.py e, no workflow, garante que o env THREADS_TOKEN do
    # passo de renovação seja lido DEPOIS da espera (nunca obsoleto).
    if not porta_aberta and not adquirir_lock("refresh-threads", _hdr_lock(ghpat)):
        print("threads lock: False — outro escritor ativo (espera esgotada)")
        return 1

    try:
        # Guarda anti-obsolescência (experimento08/12 FALSIFICOU o env fresco:
        # os secrets do job resolvem no INÍCIO do job, então o env pode estar
        # defasado se um escritor manual gravou durante a espera da trava).
        # Se o cofre tem token_id diferente E foi atualizado nas últimas6h →
        # NÃO renova nem grava: o token mais novo já está nos secrets.
        # Fail-open: sem token_id no cofre ou ilegível → segue (primeira vez).
        tid_env = hash_token(tok)
        tid_cofre, horas, _stc = ler_token_id(ghpat)
        if (tid_cofre and tid_env != tid_cofre
                and horas is not None and horas < 6):
            print("threads renovacao: adiada — cofre já tem token mais novo "
                  "que o env (sem sobrescrever)")
            return 0

        novo, st = renovar(tok)
        if not novo:
            # Falha da Meta: run vermelho (alerta) mesmo que o token ainda valha —
            # renovação quebrada tem de aparecer, não ser engolida.
            vivo = provar(tok)
            print(f"threads renovacao: False | http={st} | token ainda vale: {vivo}")
            return 1

        # Escrita tardia: se a trava expirou/outro assumiu DURANTE a renovação
        # (Meta lenta), este processo está vencido — NÃO grava secrets nem
        # metadados; o escritor novo é quem propaga.
        if not minha_trava(_hdr_lock(ghpat), "refresh-threads"):
            print("threads escrita: abortada — trava perdida/expirada após "
                  "renovação (escrita tardia bloqueada; nada foi gravado)")
            return 1

        abortada = False
        resultados = {}
        for repo, nome in DESTINOS:
            chave_r = f"{repo.split('/')[-1]}/{nome}"
            # Heartbeat POR ESCRITA: estende o TTL (+600s) imediatamente
            # antes de CADA PUT — a janela vira a duração do próprio PUT
            # (timeout ≤30–60s), não a da renovação inteira. Se a trava não
            # é mais nossa ou a extensão falha, NÃO escreve. API de secrets
            # não aceita condição (sem If-Match): limite declarado.
            if not abortada and not estender_trava(_hdr_lock(ghpat), "refresh-threads"):
                print(f"threads secret {chave_r}: bloqueado — trava vencida "
                      "durante a escrita (escrita tardia)")
                abortada = True
            if abortada:
                resultados[chave_r] = False
            else:
                resultados[chave_r] = publicar_secret(repo, nome, novo, ghpat)
        if abortada:
            print("threads: escrita abortada no meio (trava vencida) — "
                  "cofre NÃO marcado; reparo na próxima execução")
            return 1

        loc = salvar_local(novo, uid) if uid else (False, False)
        # token_id/atualizado NO cofre só quando TODOS os secrets receberam:
        # com falha parcial, marcar o cofre como "novo" faria a guarda adiar a
        # próxima tentativa de reparo (env novo × token_id antigo recente).
        if not estender_trava(_hdr_lock(ghpat), "refresh-threads"):
            print("threads cofre: abortado — trava perdida/expirada entre "
                  "secrets e cofre (escrita tardia de metadados bloqueada)")
            return 1
        vault = (atualizar_cofare_git(uid, ghpat, token_id=hash_token(novo))
                 if all(resultados.values()) else False)
    finally:
        if not porta_aberta:
            liberar_lock(_hdr_lock(ghpat), "refresh-threads")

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
