#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O retrato não pode envelhecer — e o conserto não pode ser esconder o aviso.

Medido em 10/12/2026 (run 48541494158): o `conferir-tudo` reprovou porque `O-QUE-ACONTECE.md`
carregava a medição de **08/12** enquanto o gerador já pedia **10/12** ("medido em 2026-12-08" com
65.86/dia contra "medido em 2026-12-10" com 60.72/dia). O documento é derivado de
`posts/cadencia.json` e `posts/prancheta-build.json`, que o workflow `pendencias-do-dono` reescreve
todo dia — e ninguém regerava o documento depois disso.

Este contrato prende as três pontas do conserto:

1. a cópia mínima (workflows + os dois JSON) gera **exatamente** o documento do repositório;
2. quando o dado muda de data, `--conferir` **reprova** — a verificação de dado velho continua viva,
   e não foi transformada num teste que sempre passa;
3. rodando o gerador (o que o workflow passou a fazer no mesmo run da medição) o documento fica em
   dia e `--conferir` aprova — a data nova aparece no texto, não é só o carimbo do arquivo;
4. o workflow de fato chama o gerador, versiona o arquivo e roda depois da medição; e o
   `conferir-tudo` continua com a verificação que pegou o problema.

Nada aqui toca em credencial, rede ou publicação: é cópia em diretório temporário.
"""
import datetime
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FERRAMENTAS = ["o-que-acontece.py", "auditar-agendas.py", "administrar-itch.py"]
DADOS = [os.path.join("posts", "cadencia.json"), os.path.join("posts", "prancheta-build.json")]

certos = [0]
falhas = [0]


def ok(nome, condicao, detalhe=""):
    if condicao:
        certos[0] += 1
        print("✔ " + nome)
    else:
        falhas[0] += 1
        print("✗ " + nome + ((" — " + str(detalhe)) if detalhe else ""))


def _texto(caminho):
    with open(caminho, encoding="utf-8") as f:
        return f.read()


def _copia_minima(destino):
    """Só o que o gerador lê: os workflows e os dois JSON medidos."""
    os.makedirs(os.path.join(destino, "tools"))
    os.makedirs(os.path.join(destino, "posts"))
    shutil.copytree(os.path.join(RAIZ, ".github", "workflows"),
                    os.path.join(destino, ".github", "workflows"))
    for nome in FERRAMENTAS:
        shutil.copy2(os.path.join(RAIZ, "tools", nome), os.path.join(destino, "tools", nome))
    for rel in DADOS:
        origem = os.path.join(RAIZ, rel)
        if os.path.exists(origem):
            shutil.copy2(origem, os.path.join(destino, rel))
    # `jogos/` (24 KB) entra inteiro: o retrato diz que o PRANCHETA não tem build aqui.
    if os.path.isdir(os.path.join(RAIZ, "jogos")):
        shutil.copytree(os.path.join(RAIZ, "jogos"), os.path.join(destino, "jogos"))
    # `ceifalume/` é 41 MB de build: o retrato só cita o NÚMERO de arquivos, então a cópia é um
    # esqueleto do mesmo tamanho — o contrato continua sendo o número, não o conteúdo do jogo.
    _build = os.path.join(RAIZ, "ceifalume")
    if os.path.isdir(_build):
        _quantos = len([c for c in glob.glob(os.path.join(_build, "**", "*"), recursive=True)
                        if os.path.isfile(c)])
        os.makedirs(os.path.join(destino, "ceifalume"))
        for i in range(max(_quantos - 1, 0)):
            with open(os.path.join(destino, "ceifalume", "parte-%02d.txt" % i), "w") as f:
                f.write("build de mentira, do mesmo tamanho\n")
        with open(os.path.join(destino, "ceifalume", "index.html"), "w") as f:
            f.write("<!doctype html><title>ceifalume</title>\n")


def _gerar(arvore, conferir=False):
    script = os.path.join(arvore, "tools", "o-que-acontece.py")
    args = [sys.executable, script] + (["--conferir"] if conferir else [])
    return subprocess.run(args, capture_output=True, text=True, cwd=arvore, timeout=180)


_arvore = tempfile.mkdtemp(prefix="retrato-")
try:
    _copia_minima(_arvore)
    _doc = os.path.join(_arvore, "O-QUE-ACONTECE.md")

    # 1. a cópia mínima reconstrói o documento do repositório, byte a byte
    _r = _gerar(_arvore)
    ok("a cópia mínima (workflows + cadência + prancheta) gera o documento do repositório",
       _r.returncode == 0 and _texto(_doc) == _texto(os.path.join(RAIZ, "O-QUE-ACONTECE.md")),
       (_r.stderr or _r.stdout)[-160:])

    ok("--conferir aprova o documento recém-gerado",
       _gerar(_arvore, conferir=True).returncode == 0)

    # 2. a data muda: o documento novo tem de ser percebido como velho
    _cad_path = os.path.join(_arvore, "posts", "cadencia.json")
    _cad = json.loads(_texto(_cad_path))
    _velho = _cad.get("medido_em", "2026-12-10")
    _novo = (datetime.date.fromisoformat(_velho) + datetime.timedelta(days=1)).isoformat()
    _cad["medido_em"] = _novo
    # a janela também anda: a entrega medida é o outro número que muda todo dia
    _cad["total_medido_por_dia"] = round(float(_cad.get("total_medido_por_dia") or 0) - 3.5, 2)
    with open(_cad_path, "w", encoding="utf-8") as f:
        json.dump(_cad, f, ensure_ascii=False, indent=1)

    _velho_r = _gerar(_arvore, conferir=True)
    ok("data nova no `cadencia.json` faz o `--conferir` REPROVAR (a verificação de dado velho segue viva)",
       _velho_r.returncode == 1 and "diferente dos workflows" in _velho_r.stdout,
       (_velho_r.stdout or _velho_r.stderr)[-160:])

    ok("a reprovação mostra o antes/depois que o CI imprime (no arquivo · gerado)",
       "no arquivo:" in _velho_r.stdout and "gerado:" in _velho_r.stdout
       and _velho in _velho_r.stdout and _novo in _velho_r.stdout,
       (_velho_r.stdout or "")[:160])

    # 3. o gerador conserta — e a data nova, não a antiga, é a que fica escrita
    _gerar(_arvore)
    _depois = _texto(_doc)
    ok("o gerador escreve a data nova no documento (não é só carimbo de arquivo: é o texto)",
       ("medido em %s" % _novo) in _depois and ("medido em %s" % _velho) not in _depois,
       [l for l in _depois.splitlines() if "Entrega medida do agendador" in l][:1])

    ok("depois do gerador, `--conferir` volta a aprovar",
       _gerar(_arvore, conferir=True).returncode == 0)

    _gerar(_arvore)
    ok("o gerador é reprodutível (duas execuções seguidas dão o mesmo texto)",
       _texto(_doc) == _depois)

    # 4. o workflow faz o que este teste afirma (senão o conserto é só promessa)
    _wf = _texto(os.path.join(RAIZ, ".github", "workflows", "pendencias-do-dono.yml"))
    ok("`pendencias-do-dono` roda o gerador do retrato",
       "python3 tools/o-que-acontece.py" in _wf)
    ok("`pendencias-do-dono` versiona O-QUE-ACONTECE.md no commit da medição",
       "O-QUE-ACONTECE.md" in _wf.split("git add", 1)[-1].split("git commit", 1)[0])
    ok("o gerador roda DEPOIS de medir a cadência e o build do PRANCHETA",
       _wf.index("python3 tools/o-que-acontece.py") > _wf.index("tools/medir-cadencia.py")
       and _wf.index("python3 tools/o-que-acontece.py") > _wf.index("vigia-build-prancheta.py"))
    ok("o `entrar-no-main` conhece o retrato como arquivo gerado (conflito não vira recusa)",
       "O-QUE-ACONTECE\\.md" in _texto(os.path.join(RAIZ, "tools", "entrar-no-main.sh")))

    _ct = _texto(os.path.join(RAIZ, ".github", "workflows", "conferir-tudo.yml"))
    ok("o `conferir-tudo` continua reprovando documento velho (o aviso não foi escondido)",
       "testes-o-que-acontece.py" in _ct and "o-que-acontece.py --conferir" in _ct)
finally:
    shutil.rmtree(_arvore, ignore_errors=True)

print("\n%d/%d contratos do retrato em dia passaram" % (certos[0], certos[0] + falhas[0]))
sys.exit(1 if falhas[0] else 0)
