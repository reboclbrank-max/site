#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Push recusado: categoria fechada e frase predefinida — nunca trecho do stderr.

HISTÓRICO (10/12/2026, mesmo dia, duas voltas). O run 48544471873 mostrou seis recusas seguidas do
pulso `marketing-24h` com o log dizendo apenas "concorrência/rejeição", e o `main` do repositório
parado das 12:20:30 às 12:40 — corrida explica a primeira recusa, não as seis. A primeira correção
classificou a causa e ecoou até 3 linhas do stderr **depois de uma redação por padrões**. Isso não se
sustenta: redação por padrão cobre o formato que ela conhece, não o segredo que ninguém previu, e um
único caso fora do padrão põe credencial no log.

O contrato de agora:

1. `classificar` devolve uma **categoria fechada** (nove, e nada fora delas);
2. `mensagem_da_causa` devolve uma **frase predefinida** por categoria — constante do arquivo,
   montada sem nenhum pedaço do stderr;
3. o script **não ecoa stderr**: nem bruto, nem redigido, nem "3 primeiras linhas";
4. no caso de erro real (servidor inalcançável com credencial embutida na URL), o log mostra a
   categoria e a frase, e **nenhum fragmento** da URL ou do token aparece — testado de ponta a ponta
   num repositório local de mentira;
5. o comportamento que já existia continua: entra por rebase quando o main andou sem conflito, e
   recusa com o nome do arquivo quando o conflito é em arquivo que não é gerado.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(RAIZ, "tools", "entrar-no-main.sh")
FONTE = open(SCRIPT, encoding="utf-8").read()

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


def _categoria(texto):
    return _rodar("--classificar", texto).stdout.strip()


def _mensagem(codigo):
    return _rodar("--mensagem", codigo).stdout.strip()


# ── 1. distinção entre causas ─────────────────────────────────────────────────────────────────
_CASOS = [
    ("remote: error: GH006: Protected branch update failed for refs/heads/main.\n"
     "error: failed to push some refs to 'https://github.com/o/r.git'", "protecao-branch", "GH006"),
    ("! [remote rejected] HEAD -> main (push declined due to repository rule violations)",
     "regra-repositorio", "ruleset"),
    ("remote: error: GH013: Repository rule violations found for refs/heads/main.",
     "regra-repositorio", "GH013"),
    ("remote: error: GH013: Repository rule violations found for refs/heads/main.\n"
     "remote: - GITHUB PUSH PROTECTION\nremote:     - Push cannot contain secrets",
     "protecao-segredo", "push protection"),
    ("remote: error: GH009: secret scanning blocked this push", "protecao-segredo", "GH009"),
    ("error: failed to push some refs\n ! [rejected] HEAD -> main (fetch first)", "corrida", "fetch first"),
    ("fatal: refusing to update checked out branch... non-fast-forward", "corrida", "non-fast-forward"),
    ("! [remote rejected] HEAD -> main (shallow update not allowed)", "clone-raso", "shallow"),
    ("remote: Permission to o/r.git denied to bot.\nfatal: unable to access: 403",
     "permissao-credencial", "permission"),
    ("fatal: Authentication failed for a URL", "permissao-credencial", "authentication"),
    ("fatal: unable to access: Could not resolve host: github.com", "rede-transporte", "DNS"),
    ("fatal: the remote end hung up unexpectedly", "rede-transporte", "conexão"),
    ("error: RPC failed; HTTP 413 curl 22 The requested URL returned error: 413", "tamanho", "413"),
    ("algo completamente novo que ninguém previu", "nao-classificada", "desconhecido"),
]
for _texto, _esperado, _porque in _CASOS:
    _obtido = _categoria(_texto)
    ok("classifica %s como %s" % (_porque, _esperado), _obtido == _esperado, _obtido)

ok("o 'failed to push some refs' do git NÃO basta para chamar de corrida",
   _categoria("remote: error: GH006: Protected branch update failed\n"
              "error: failed to push some refs to 'https://github.com/o/r.git'") == "protecao-branch")

_CATEGORIAS = ["protecao-branch", "protecao-segredo", "regra-repositorio", "clone-raso", "corrida",
               "permissao-credencial", "tamanho", "rede-transporte", "recusa-sem-marca",
               "nao-classificada"]
ok("existem exatamente dez categorias, todas com frase predefinida e distinta", 
   len({_mensagem(c) for c in _CATEGORIAS}) == 10,
   [(_c, _mensagem(_c)) for _c in _CATEGORIAS])
ok("a frase de cada categoria é constante do arquivo (não é montada com o stderr)",
   all(m and m in FONTE for m in (_mensagem(c) for c in _CATEGORIAS)))

# ── 2. o script não ecoa stderr (nem bruto, nem redigido) ────────────────────────────────────
ok("o script não tem função de redação por padrão (a que só cobre o formato conhecido)",
   "redigir()" not in FONTE and "--redigir" not in FONTE)
ok("nenhuma linha de log interpola o stderr capturado",
   not re.search(r"log\s+[^\n]*\$(saida|\{saida\})", FONTE))
# Regressão real de 10/12/2026: ao reescrever o bloco de diagnóstico, a guarda de identidade
# (`git config user.name` quando o run não configurou) foi apagada junto, e o `git rebase` passou a
# morrer com "empty ident name" em todo repositório sem identidade — o log dizia "push recusado".
# Este contrato impede que a guarda suma de novo.
ok("a guarda de identidade do git continua no script (sem ela o rebase morre e o log mente)",
   re.search(r"\[ -n \"\$\(git config user\.name \|\| true\)\" \] \|\| git config user\.name", FONTE)
   and "casa@rebocl.local" in FONTE)

ok("o stderr do push E do fetch é capturado em variável, nunca herdado pelo log",
   "saida=$(git push" in FONTE and "saida_fetch=$(git fetch" in FONTE
   and not re.search(r"git (push|fetch)[^\n]*2>&1\s*\|", FONTE))

# ── 3. erro real: servidor inalcançável com credencial embutida na URL ──────────────────────
_base = tempfile.mkdtemp(prefix="push-diagnostico-")
_SEGREDO = "ghp_FAKE000111222333444555666"
_URL = "http://dono:%s@127.0.0.1:9/repo.git" % _SEGREDO
try:
    _repo = os.path.join(_base, "repo")
    os.makedirs(_repo)
    subprocess.run(["git", "init", "-q"], cwd=_repo, check=True)
    subprocess.run(["git", "config", "user.name", "teste"], cwd=_repo, check=True)
    subprocess.run(["git", "config", "user.email", "teste@local"], cwd=_repo, check=True)
    with open(os.path.join(_repo, "estado.json"), "w") as f:
        f.write('{"n": 1}\n')
    subprocess.run(["git", "add", "estado.json"], cwd=_repo, check=True)
    subprocess.run(["git", "commit", "-qm", "primeiro"], cwd=_repo, check=True)
    subprocess.run(["git", "remote", "add", "origin", _URL], cwd=_repo, check=True)
    subprocess.run(["git", "symbolic-ref", "HEAD", "refs/heads/main"], cwd=_repo, check=True)
    with open(os.path.join(_repo, "estado.json"), "w") as f:
        f.write('{"n": 2}\n')
    subprocess.run(["git", "add", "estado.json"], cwd=_repo, check=True)
    subprocess.run(["git", "commit", "-qm", "segundo"], cwd=_repo, check=True)

    _r = _rodar("teste de servidor inalcançável", cwd=_repo, env=dict(os.environ, TENTATIVAS="1"))
    _saida = _r.stdout + _r.stderr
    ok("servidor inalcançável é diagnosticado como rede/transporte (mesmo caindo no fetch)",
       "rede/transporte" in _saida, _saida[-200:])
    ok("o log mostra a frase PREDEFINIDA da categoria",
       _mensagem("rede-transporte") in _saida, _saida[-200:])
    ok("o log não traz o token que estava na URL", _SEGREDO not in _saida)
    ok("o log não traz usuário, host nem caminho da URL de origem",
       "dono:" not in _saida and "127.0.0.1" not in _saida and "repo.git" not in _saida)
    ok("o log não traz nenhum fragmento do stderr do git (sem 'fatal:' arbitrário)",
       "fatal:" not in _saida.replace("::error::", ""), _saida[-200:])
    ok("o commit que não entrou no main continua existindo localmente (nada é perdido)",
       subprocess.run(["git", "log", "--oneline", "-1"], cwd=_repo,
                      capture_output=True, text=True).stdout.strip().endswith("segundo"))
finally:
    shutil.rmtree(_base, ignore_errors=True)

# ── 4. comportamento que já existia, num repositório local de mentira ───────────────────────
def _git(*args, cwd):
    return subprocess.run(["git"] + list(args), cwd=cwd, capture_output=True, text=True, timeout=120)


_base2 = tempfile.mkdtemp(prefix="entrar-no-main-")
try:
    _bare = os.path.join(_base2, "remoto.git")
    os.makedirs(_bare)
    _git("init", "--bare", "-q", "-b", "main", cwd=_bare)

    def clonar(nome):
        destino = os.path.join(_base2, nome)
        _git("clone", "-q", _bare, destino, cwd=_base2)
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
    with open(os.path.join(_a, "outro.txt"), "w") as f:
        f.write("do a\n")
    _git("add", "outro.txt", cwd=_a)
    _git("commit", "-qm", "mexe no a", cwd=_a)
    _git("push", "-q", "origin", "main", cwd=_a)
    with open(os.path.join(_b, "estado.json"), "w") as f:
        f.write('{"n": 2}\n')
    _git("add", "estado.json", cwd=_b)
    _git("commit", "-qm", "mexe no b", cwd=_b)
    _r = _rodar("teste de caminho feliz", cwd=_b, env=dict(os.environ, TENTATIVAS="2"))
    ok("com o main andado, o script entra no main pelo rebase",
       _r.returncode == 0 and "no main por rebase" in _r.stdout, (_r.stdout or _r.stderr)[-200:])

    _c = clonar("c")
    with open(os.path.join(_c, "estado.json"), "w") as f:
        f.write('{"n": 3}\n')
    _git("add", "estado.json", cwd=_c)
    _git("commit", "-qm", "mexe no c", cwd=_c)
    _d = clonar("d")
    with open(os.path.join(_d, "estado.json"), "w") as f:
        f.write('{"n": 99}\n')
    _git("add", "estado.json", cwd=_d)
    _git("commit", "-qm", "mexe no d", cwd=_d)
    _push = _git("push", "-q", "origin", "main", cwd=_d)
    ok("o cenário de conflito realmente mexeu no main", _push.returncode == 0, _push.stderr[-160:])
    _r2 = _rodar("teste de conflito", cwd=_c, env=dict(os.environ, TENTATIVAS="1"))
    ok("conflito em arquivo não gerado é RECUSADO com o nome do arquivo",
       _r2.returncode != 0 and "estado.json" in (_r2.stdout + _r2.stderr),
       (_r2.stdout + _r2.stderr)[-200:])
finally:
    shutil.rmtree(_base2, ignore_errors=True)

print("\n%d/%d contratos do push diagnosticado passaram" % (certos[0], certos[0] + falhas[0]))
sys.exit(1 if falhas[0] else 0)
