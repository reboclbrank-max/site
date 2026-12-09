#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Vigia da renovação do Threads — detecta AUSÊNCIA prolongada, não só falha
de um run que começou (ordem do dono, 08/12/2026).

Dois sinais independentes:
  A. último run com status=success do refresh-threads.yml (API de Actions do
     site com o token do próprio repositório — permissions: actions: read);
  B. `threads.atualizado` (dd/mm/aaaa) no cofre de METADADOS do base (GHPAT).

Alerta (ntfy) quando: sem run success há mais de LIMITE_RUN_H (96h = cron de
3d + margem) OU cofre sem atualizado há mais de LIMITE_COFRE_D (5d).

O que NÃO faz (limitações declaradas):
  * não confirma recebimento no dispositivo — o ntfy só devolve o ACEITE do
    envio (HTTP 200/201), o que este script imprime como "aceitou";
  * não vigia a si mesmo — falha do vigia vira run vermelho (sem meta-vigia);
  * cron do GitHub pode atrasar/pular — por isso a margem de24h e o sinal B.

Nenhum valor é impresso: só booleanos, contagens e códigos HTTP.
"""
import base64
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

REFRESH_YML = "refresh-threads.yml"
LIMITE_RUN_H = 96      # cron a cada3d (72h) + margem de24h
LIMITE_COFRE_D = 5     # cofre a cada3d + margem
COFRE_URL = ("https://api.github.com/repos/reboclbrank-max/base/"
             "contents/ferramentas/cofare.json")
RUNS_URL = ("https://api.github.com/repos/reboclbrank-max/site/actions/workflows/"
            + REFRESH_YML + "/runs?status=success&per_page=1")


def _http(url, headers=None, timeout=30):
    """GET JSON; devolve (dict, status). Nunca imprime corpo."""
    h = {"User-Agent": "vigia-renovacao"}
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


def ultimo_run_success(tok_repo):
    """(iso_utc_ou_None, http_status) do último refresh bem-sucedido (sinal A)."""
    d, st = _http(RUNS_URL, headers={
        "Authorization": f"Bearer {tok_repo}",
        "Accept": "application/vnd.github+json"})
    runs = d.get("workflow_runs") or []
    if st != 200 or not runs:
        return None, st
    return runs[0].get("updated_at"), st


def cofre_atualizado(ghpat):
    """(idade_em_dias_ou_None, http_status) do threads.atualizado (sinal B).
    None = ilegível (falha de leitura, NÃO é ausência de renovação)."""
    d, st = _http(COFRE_URL, headers={
        "Authorization": f"Bearer {ghpat}",
        "Accept": "application/vnd.github+json"})
    if st != 200 or not d.get("content"):
        return None, st
    try:
        txt = base64.b64decode(d["content"]).decode()
        quando = json.loads(txt).get("threads", {}).get("atualizado")
        data = datetime.datetime.strptime(quando, "%d/%m/%Y")
    except Exception:
        return None, st
    idade = datetime.datetime.now() - data
    return idade.total_seconds() / 86400.0, st


def idade_horas(iso_utc):
    """Idade em horas de um timestamp ISO do GitHub (Z)."""
    try:
        data = datetime.datetime.fromisoformat(iso_utc.replace("Z", "+00:00"))
    except Exception:
        return None
    agora = datetime.datetime.now(datetime.timezone.utc)
    return (agora - data).total_seconds() / 3600.0


def publicar_ntfy(topico, titulo, mensagem):
    """POST no ntfy; devolve (aceou_bool, http_status).
    ACEITE do servidor (200/201) ≠ recebimento comprovado no dispositivo —
    esta limitação é sempre impressa junto."""
    if not topico:
        return False, 0
    req = urllib.request.Request(
        f"https://ntfy.sh/{urllib.parse.quote(topico)}",
        data=mensagem.encode(),
        headers={"Title": titulo, "User-Agent": "vigia-renovacao"})
    try:
        r = urllib.request.urlopen(req, timeout=30)
        return r.status in (200, 201), r.status
    except urllib.error.HTTPError as e:
        return e.code in (200, 201), e.code
    except Exception:
        return False, 0


def _publicar_flag(aceou):
    """Marca no GITHUB_OUTPUT que este run JÁ publicou no ntfy — o passo de
    envelope do workflow (if: failure) usa isso para NÃO duplicar o alerta."""
    destino = os.environ.get("GITHUB_OUTPUT")
    if destino:
        try:
            with open(destino, "a", encoding="utf-8") as f:
                f.write("publicou=%s\n" % ("true" if aceou else "false"))
        except Exception:
            pass


def main():
    simular = os.environ.get("SIMULAR_AUSENCIA") == "true"
    tok_repo = os.environ.get("GITHUB_TOKEN", "")
    ghpat = os.environ.get("GHPAT", "")
    topico = os.environ.get("NTFY_TOPIC", "")

    run_iso, st_a = ultimo_run_success(tok_repo)
    run_h = idade_horas(run_iso) if run_iso else None
    cof_d, st_b = cofre_atualizado(ghpat)

    leitura_ok_a = st_a == 200
    leitura_ok_b = st_b == 200
    print("vigia: run_success existe:", bool(run_iso), "| http:", st_a)
    print("vigia: run idade_h:", None if run_h is None else round(run_h, 1))
    print("vigia: cofre idade_d:", None if cof_d is None else round(cof_d, 1),
          "| http:", st_b)

    if not leitura_ok_a or not leitura_ok_b:
        # Falha de LEITURA não é ausência de renovação: run vermelho com
        # motivo próprio (o alerta empurra o dono a olhar a causa).
        print("vigia: False | motivo: falha de leitura (A http=%s, B http=%s)"
              % (st_a, st_b))
        aceou, code = publicar_ntfy(
            topico, "site vigia-renovacao com ERRO DE LEITURA",
            f"run {os.environ.get('RUN_ID', '?')} — o vigia não conseguiu ler "
            "os sinais (A=%s, B=%s); isto NÃO é ausência de renovação" % (st_a, st_b))
        print("vigia ntfy aceitou:", aceou, "| HTTP:", code)
        print("vigia recebimento no dispositivo: não comprovável (limitação do canal)")
        _publicar_flag(aceou)
        return 1

    ausente = (simular or run_h is None or run_h > LIMITE_RUN_H
               or cof_d is None or cof_d > LIMITE_COFRE_D)
    print("vigia: simular:", simular)
    print("vigia: ausencia_prolongada:", ausente)
    if not ausente:
        print("vigia: True — renovações dentro da janela")
        return 0

    aceou, code = publicar_ntfy(
        topico, "site vigia-renovacao: AUSÊNCIA de renovação",
        f"run {os.environ.get('RUN_ID', '?')} — sem renovação do Threads há "
        f"{'' if run_h is None else str(round(run_h,1)) + 'h (run) / '}"
        f"{'' if cof_d is None else str(round(cof_d,1)) + 'd (cofre)'}"
        + (" [SIMULAÇÃO de teste]" if simular else ""))
    print("vigia ntfy aceitou:", aceou, "| HTTP:", code)
    print("vigia recebimento no dispositivo: não comprovável (limitação do canal)")
    _publicar_flag(aceou)
    if not aceou:
        print("vigia: False | motivo: envio ntfy recusado")
        return 1
    return 1  # ausência = run vermelho (alerta duplo: ntfy + run)


def protegida():
    """Exceção não tratada NÃO pode morrer em silêncio: publica "com ERRO"
    (dizendo que NÃO confirma ausência) e sai1. O flag publicou= impede o
    envelope do workflow de duplicar."""
    try:
        return main()
    except Exception as e:  # noqa: BLE001 — qualquer erro vira alerta
        print("vigia: excecao nao tratada:", type(e).__name__,
              str(e)[:120])
        aceou, code = publicar_ntfy(
            os.environ.get("NTFY_TOPIC", ""),
            "site vigia-renovacao COM ERRO",
            "o vigia NAO completou (excecao) — isto NAO confirma ausencia "
            "de renovacao nem recebimento de nada")
        print("vigia ntfy aceitou:", aceou, "| HTTP:", code)
        print("vigia recebimento no dispositivo: não comprovável (limitação do canal)")
        _publicar_flag(aceou)
        return 1


if __name__ == "__main__":
    sys.exit(protegida())
