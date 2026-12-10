#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O push recusado precisa dizer POR QUE — sem vazar credencial no log.

Medido em 10/12/2026 (run 48544471873): o pulso `marketing-24h` tentou seis vezes entre 12:20:33 e
12:21:39 e o log só dizia "push recusado: concorrência/rejeição; detalhes sensíveis omitidos". O
`main` do repositório estava **parado** das 12:20:30 às 12:40 — corrida explica a primeira recusa,
não as seis — e não havia como saber o que o servidor tinha respondido, porque o stderr era
escondido por inteiro.

Este contrato julga três coisas:

1. `classificar` separa as causas pela marca própria do servidor (o git imprime
   "failed to push some refs" em TODA recusa, então isso não separa nada);
2. `redigir` limpa URL autenticada, token solto, `Authorization`/`Bearer` e `password=` antes de
   qualquer eco — **e não estraga o diagnóstico** (GH006 continua legível);
3. o caminho feliz e a recusa por conflito continuam funcionando de verdade, num repositório
   local de mentira: nada aqui toca no GitHub, em credencial real ou em publicação.

Para os dois primeiros o script expõe `--classificar` e `--redigir`, que não empurram nada.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(RAIZ, "tools", "entrar-no-main.sh")

certos = [0]
falhas = [0]


def ok(nome, condicao, detalhe=""):
    if condicao:
        certos[0] += 1
        print("✔ " + nome)
    else:
        falhas[0] += 1
        print("✗ " + nome + ((" — " + str(detalhe)) if detalhe else ""))


def _rodar(*args, cwd=None, env=None):
    return subprocess.run(["bash", SCRIPT] + list(args), capture_output=True, text=True,
                          cwd=cwd or RAIZ, timeout=180, env=env)


def _classificar(texto):
    return _rodar("--classificar", texto).stdout.strip()


def _redigir(texto):
    return _rodar("--redigir", texto).stdout.rstrip("\n")


# ── 1. classificação por evidência ────────────────────────────────────────────────────────────
_CASOS = [
    ("remote: error: GH006: Protected branch update failed for refs/heads/main.\n"
     "error: failed to push some refs to 'https://github.com/o/r.git'",
     "proteção de branch", "GH006"),
    ("! [remote rejected] HEAD -> main (push declined due to repository rule violations)",
     "regra de repositório", "ruleset"),
    ("remote: error: GH013: Repository rule violations found for refs/heads/main.",
     "regra de repositório", "GH013"),
    ("error: failed to push some refs\n ! [rejected] HEAD -> main (fetch first)",
     "corrida", "fetch first"),
    ("fatal: refusing to update checked out branch... non-fast-forward",
     "corrida", "non-fast-forward"),
    ("! [remote rejected] HEAD -> main (shallow update not allowed)",
     "clone raso", "shallow"),
    ("remote: Permission to o/r.git denied to bot.\nfatal: unable to access: 403",
     "permissão/credencial", "permission"),
    ("fatal: Authentication failed for 'https://github.com/o/r.git'",
     "permissão/credencial", "authentication"),
    ("fatal: unable to access 'https://github.com/o/r.git/': Could not resolve host: github.com",
     "rede/transporte", "DNS"),
    ("fatal: the remote end hung up unexpectedly", "rede/transporte", "conexão"),
    ("error: RPC failed; HTTP 413 curl 22 The requested URL returned error: 413",
     "tamanho", "413"),
    ("algo completamente novo que ninguém previu", "não classificada", "desconhecido"),
]

for _texto, _esperado, _porque in _CASOS:
    _obtido = _classificar(_texto)
    ok("classifica %s como %s" % (_porque, _esperado), _esperado in _obtido, _obtido)

ok("o 'failed to push some refs' do git NÃO basta para chamar de corrida",
   "corrida" not in _classificar(
       "remote: error: GH006: Protected branch update failed\n"
       "error: failed to push some refs to 'https://github.com/o/r.git'"))

# ── 2. redação de mensagem sensível ──────────────────────────────────────────────────────────
_SEGREDOS = [
    "ghp_ABCdef1234567890qwerty",
    "github_pat_11ABCDEFG0abcdefghij",
    "x-access-token:ghp_ZZZ999888777",
    "access_token=abcdef1234567890abcdef",
]

_URL_AUTENTICADA = ("fatal: unable to access "
                    "'https://x-access-token:ghp_ABCdef1234567890qwerty@github.com/o/r.git/'")
_S = _redigir(_URL_AUTENTICADA)
ok("a URL autenticada perde a credencial", "ghp_ABCdef1234567890qwerty" not in _S, _S)
ok("a URL autenticada mantém o servidor (o diagnóstico não se perde)",
   "github.com" in _S and "***" in _S, _S)

_P = _redigir("fatal: Authentication failed for "
              "'https://user:github_pat_11ABCDEFG0abcdefghij@github.com/o/r.git'")
ok("token `github_pat_...` embutido em URL some", "github_pat_11ABCDEFG0abcdefghij" not in _P, _P)

_C = _redigir("x-access-token:ghp_ZZZ999888777")
ok("`x-access-token:` não sai no log", "ghp_ZZZ999888777" not in _C and "***" in _C, _C)

_H = _redigir("Authorization: Bearer abcdef1234567890abcdef")
ok("cabeçalho `Authorization: Bearer` é mascarado",
   "abcdef1234567890abcdef" not in _H and "***" in _H, _H)

_Q = _redigir("https://github.com/o/r.git?access_token=abcdef1234567890abcdef&x=1")
ok("token em query string é mascarado", "abcdef1234567890abcdef" not in _Q, _Q)

_D = _redigir("remote: error: GH006: Protected branch update failed for refs/heads/main.")
ok("a redação NÃO apaga a causa (GH006 continua legível)",
   "GH006" in _D and "Protected branch" in _D, _D)

_G = _redigir("! [rejected] HEAD -> main (fetch first)")
ok("a redação NÃO apaga o 'fetch first'", "fetch first" in _G, _G)

ok("nada da lista de segredos sobrevive a uma mensagem que traga todos",
   not any(s in _redigir(" | ".join(_SEGREDOS)) for s in _SEGREDOS),
   _redigir(" | ".join(_SEGREDOS)))

# O limite tem de estar ESCRITO no script: sem isso, alguém confia na redação para um segredo que
# ela não conhece e o log vira o vazamento que ela deveria evitar.
ok("o script declara o limite da redação (formato reconhecido, não conteúdo adivinhado)",
   "LIMITE DECLARADO" in open(SCRIPT, encoding="utf-8").read())

ok("`--classificar` e `--redigir` não empurram nada (só respondem)",
   _rodar("--classificar", "x").returncode == 0 and _rodar("--redigir", "x").returncode == 0)

# ── 3. comportamento real do script, num repositório local de mentira ───────────────────────
def _git(*args, cwd):
    return subprocess.run(["git"] + list(args), cwd=cwd, capture_output=True, text=True, timeout=120)


_base = tempfile.mkdtemp(prefix="entrar-no-main-")
try:
    _bare = os.path.join(_base, "remoto.git")
    os.makedirs(_bare)
    _git("init", "--bare", "-q", "-b", "main", cwd=_bare)

    def clonar(nome):
        destino = os.path.join(_base, nome)
        _git("clone", "-q", _bare, destino, cwd=_base)
        _git("checkout", "-q", "-b", "main", cwd=destino) if _git(
            "rev-parse", "--verify", "main", cwd=destino).returncode else None
        _git("config", "user.name", "teste", cwd=destino)
        _git("config", "user.email", "teste@local", cwd=destino)
        return destino

    _a = clonar("a")
    with open(os.path.join(_a, "estado.json"), "w") as f:
        f.write('{"n": 1}\n')
    _git("add", "estado.json", cwd=_a)
    _git("commit", "-qm", "primeiro", cwd=_a)
    _git("push", "-q", "-u", "origin", "main", cwd=_a)

    _b = clonar("b")
    _b_ok = os.path.isdir(_b)
    ok("o clone de teste enxerga o main", _b_ok and os.path.exists(os.path.join(_b, "estado.json")))

    # caminho feliz: o main andou, o script reconcilia e entra
    with open(os.path.join(_a, "outro.txt"), "w") as f:
        f.write("do a\n")
    _git("add", "outro.txt", cwd=_a)
    _git("commit", "-qm", "mexe no a", cwd=_a)
    _git("push", "-q", "origin", "main", cwd=_a)
    with open(os.path.join(_b, "estado.json"), "w") as f:
        f.write('{"n": 2}\n')
    _git("add", "estado.json", cwd=_b)
    _git("commit", "-qm", "mexe no b", cwd=_b)
    _env = dict(os.environ, TENTATIVAS="2")
    _r = _rodar("teste de caminho feliz", cwd=_b, env=_env)
    ok("com o main andado, o script entra no main pelo rebase",
       _r.returncode == 0 and "no main por rebase" in _r.stdout, (_r.stdout or _r.stderr)[-200:])

    # recusa de verdade: conflito em arquivo que NÃO é gerado
    _c = clonar("c")
    with open(os.path.join(_c, "estado.json"), "w") as f:
        f.write('{"n": 3}\n')
    _git("add", "estado.json", cwd=_c)
    _git("commit", "-qm", "mexe no c", cwd=_c)
    # quem mexe no main agora é um clone NOVO: o clone `a` já está atrás (o `b` empurrou um merge)
    # e um push recusado aqui faria o "conflito" não acontecer — foi assim que este contrato quase
    # passou testando nada.
    _d = clonar("d")
    with open(os.path.join(_d, "estado.json"), "w") as f:
        f.write('{"n": 99}\n')
    _git("add", "estado.json", cwd=_d)
    _git("commit", "-qm", "mexe no d", cwd=_d)
    _push = _git("push", "-q", "origin", "main", cwd=_d)
    ok("o cenário de conflito realmente mexeu no main (o push do lado oposto entrou)",
       _push.returncode == 0, _push.stderr[-160:])
    _r2 = _rodar("teste de conflito", cwd=_c, env=dict(os.environ, TENTATIVAS="1"))
    ok("conflito em arquivo não gerado é RECUSADO com o nome do arquivo",
       _r2.returncode != 0 and "estado.json" in (_r2.stdout + _r2.stderr),
       (_r2.stdout + _r2.stderr)[-200:])
    ok("a recusa não vaza URL com credencial nem token",
       not re.search(r"gh[pousr]_[A-Za-z0-9]{8,}|x-access-token:[^@\s]+@", _r.stdout + _r2.stdout))
finally:
    shutil.rmtree(_base, ignore_errors=True)

print("\n%d/%d contratos do push diagnosticado passaram" % (certos[0], certos[0] + falhas[0]))
sys.exit(1 if falhas[0] else 0)
