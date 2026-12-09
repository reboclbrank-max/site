#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Vigia do vigia: o cron de tools/vigia-renovacao.py executa?

Detecta "cron que NUNCA executou" (o run falhando o e-mail do GitHub NÃO
detecta: e-mail só sai de run que EXISTS e falhou). Este check tem cron
PRÓPRIO (workflow separado) e alerta se a última execução COMPLETA do
vigia tem >48h ou se nunca houve nenhuma.

Limitação declarada: ambos os crons vivem no GitHub Actions — uma falha de
plataforma esconde os dois; e o envio ntfy é aceite do servidor, não
recebimento comprovado. Monitor verdadeiramente independente = fora do
GitHub (relógio do dono / serviço externo).

Sai0 = vigia recente; sai1 = ausente. Sem segredos; imprime só idades.
"""
import json
import os
import sys
import time
import urllib.request

REPO = "reboclbrank-max/site"
WORKFLOW = "vigia-renovacao.yml"
LIMITE_H = 48


def main():
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        print("vigia-do-vigia: False | motivo: sem GITHUB_TOKEN")
        return 1
    url = (f"https://api.github.com/repos/{REPO}/actions/workflows/"
           f"{WORKFLOW}/runs?status=completed&per_page=1")
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "vigia-do-vigia"})
    try:
        r = urllib.request.urlopen(req, timeout=30)
        d = json.loads(r.read().decode())
    except Exception as e:
        print("vigia-do-vigia: False | motivo: falha de leitura:",
              type(e).__name__)
        return 1
    runs = d.get("workflow_runs") or []
    if not runs:
        print("vigia-do-vigia: False | motivo: vigia nunca executou")
        return 1
    criado = runs[0].get("created_at", "")
    try:
        ts = time.mktime(time.strptime(criado, "%Y-%m-%dT%H:%M:%SZ"))
    except Exception:
        print("vigia-do-vigia: False | motivo: data ilegível:", bool(criado))
        return 1
    idade_h = (time.time() - ts) / 3600.0
    ok = idade_h <= LIMITE_H
    print("vigia-do-vigia: ultima_execucao_h:", round(idade_h, 1),
          "| limite_h:", LIMITE_H, "| recente:", ok)
    print("vigia-do-vigia: nota — HTTP200/aceite do ntfy não prova "
          "recebimento no dispositivo")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
