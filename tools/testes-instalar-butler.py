#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contratos do `tools/instalar-butler.py` — offline, sem rede, sem chave e SEM ENVIAR NADA.

O que é provado aqui (e por que cada um importa):

  * a versão e os digestos são PRESOS no arquivo e não vêm de variável de ambiente: um
    `BUTLER_VERSAO=latest` no ambiente não pode trocar o que roda no CI;
  * zip com digesto errado é RECUSADO antes de extrair — e o binário de dentro não chega a rodar
    (há um canário que prova: se ele tivesse executado, deixaria marca);
  * binário que responde versão ou commit diferentes do presos é RECUSADO;
  * zip com `..`, caminho absoluto ou link simbólico é RECUSADO (extração não escreve fora);
  * falha não deixa meia instalação no destino;
  * o script NÃO faz `butler login`, NÃO lê `ITCH_API_KEY`/`BUTLER_API_KEY` e NÃO empurra build;
  * os dois workflows que precisam do butler passam por este instalador e não baixam mais
    `LATEST` na mão.

O "download" dos testes é um `file://` local: exercita o mesmo caminho de código (urllib → digesto
→ extração → chmod → `butler version`) sem tocar a internet.
"""
import hashlib
import importlib.util
import io
import os
import re
import subprocess
import sys
import tempfile
import zipfile

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAMINHO = os.path.join(RAIZ, "tools", "instalar-butler.py")
spec = importlib.util.spec_from_file_location("instalar_butler", CAMINHO)
ib = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ib)

certos, falhas = 0, 0


def ok(nome, cond, detalhe=""):
    global certos, falhas
    if cond:
        certos += 1
        print("✔ " + nome)
    else:
        falhas += 1
        print("✘ " + nome + (" — " + detalhe if detalhe else ""))


def fonte():
    with open(CAMINHO, encoding="utf-8") as f:
        return f.read()


def linha_de_versao(versao=None, ref=None):
    return "v%s, built on Oct  6 2026 @ 04:11:19, ref %s" % (versao or ib.VERSAO, ref or ib.REF)


def butler_falso(pasta, versao=None, ref=None, canario=None):
    """Script que responde como o butler e, se pedido, deixa marca de que foi executado."""
    caminho = os.path.join(pasta, "butler")
    marca = ""
    if canario:
        marca = 'printf "executou" > %s\n' % canario
    with open(caminho, "w", encoding="utf-8") as f:
        f.write("#!/bin/sh\n%sprintf '%s\\n'\n" % (marca, linha_de_versao(versao, ref)))
    os.chmod(caminho, 0o755)
    return caminho


def montar_zip(destino, membros):
    """membros: lista de (nome, bytes) ou (nome, None, 'symlink', alvo)."""
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
        for item in membros:
            if len(item) == 2:
                z.writestr(item[0], item[1])
            else:
                info = zipfile.ZipInfo(item[0])
                info.external_attr = (0o120777 << 16)
                z.writestr(info, item[3])
    return destino


def sha(caminho):
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def url_de(caminho):
    return "file://" + os.path.abspath(caminho)


pasta_temp = tempfile.mkdtemp(prefix="teste-butler-")


def cenario(nome_pasta, membros):
    pasta = os.path.join(pasta_temp, nome_pasta)
    os.makedirs(pasta)
    z = montar_zip(os.path.join(pasta, "butler.zip"), membros)
    return entrada_de(pasta), z


def entrada_de(pasta):
    """Monta binário falso + zip com digestos coerentes, para o caminho feliz."""
    return pasta


def pacote_bom(pasta, versao=None, ref=None, canario=None, extra=()):
    """Cria pasta com butler falso dentro de um zip e devolve (zip, sha_zip, sha_binario)."""
    os.makedirs(pasta, exist_ok=True)
    dentro = os.path.join(pasta, "conteudo")
    os.makedirs(dentro, exist_ok=True)
    caminho = butler_falso(dentro, versao, ref, canario)
    membros = [("butler", open(caminho, "rb").read())] + list(extra)
    z = montar_zip(os.path.join(pasta, "pacote.zip"), membros)
    return z, sha(z), sha(caminho)


# ── 1. o que está preso não vem do ambiente ───────────────────────────────────────────────────
def teste_pinagem():
    f = fonte()
    ok("a versão é um número preso, não `LATEST`", re.search(r'^VERSAO = "\d+\.\d+\.\d+"', f, re.M) is not None)
    ok("o ref é um commit preso", re.search(r'^REF = "[0-9a-f]{40}"', f, re.M) is not None)
    ok("os dois digestos são sha256 completos",
       len(re.findall(r'^SHA256_[A-Z]+ = "[0-9a-f]{64}"', f, re.M)) == 2)
    ok("a URL de download cita a versão presa",
       "LATEST" not in ib.URL_BROTH and "/%s/" % ib.VERSAO in ib.URL_BROTH, ib.URL_BROTH)
    ok("nenhum digesto/versão sai de variável de ambiente",
       not re.search(r"environ.*(SHA256|VERSAO|BUTLER_VERSAO|BUTLER_SHA)", f))


# ── 2. caminho feliz completo, sem rede ───────────────────────────────────────────────────────
def teste_caminho_feliz():
    pasta = os.path.join(pasta_temp, "feliz")
    z, sha_zip, sha_bin = pacote_bom(pasta, extra=[("libc7zip.so", b"lib")])
    destino = os.path.join(pasta, "instalado")
    final = ib.instalar(destino, url=url_de(z), sha_zip=sha_zip, sha_binario=sha_bin,
                        conferir_plataforma_=False)
    ok("instala no destino e devolve o caminho", final == os.path.join(destino, "butler"), final)
    ok("o binário sai executável", os.access(final, os.X_OK))
    ok("as bibliotecas do zip vão junto", os.path.exists(os.path.join(destino, "libc7zip.so")))
    ok("o destino não guarda o zip baixado", not any(n.endswith(".zip") for n in os.listdir(destino)))
    ok("`--conferir` aprova o que acabou de ser instalado",
       ib.conferir_instalacao(final, sha_binario=sha_bin).startswith("v" + ib.VERSAO))

    # cópia adulterada é recusada pelo mesmo `--conferir`
    with open(final, "ab") as f:
        f.write(b"# adulterado")
    try:
        ib.conferir_instalacao(final, sha_binario=sha_bin)
        ok("binário adulterado é recusado", False, "passou sem recusar")
    except ib.FalhaAoInstalar as erro:
        ok("binário adulterado é recusado", "não confere" in str(erro), str(erro))


# ── 3. digesto errado: recusa ANTES de extrair e de executar ─────────────────────────────────
def teste_digesto_errado():
    pasta = os.path.join(pasta_temp, "digesto")
    canario = os.path.join(pasta, "canario.txt")
    os.makedirs(pasta)
    z, sha_zip, sha_bin = pacote_bom(os.path.join(pasta, "bom"), canario=canario)
    destino = os.path.join(pasta, "instalado")
    errado = "0" * 64
    try:
        ib.instalar(destino, url=url_de(z), sha_zip=errado, sha_binario=sha_bin,
                    conferir_plataforma_=False)
        ok("zip com digesto errado é recusado", False, "instalou mesmo assim")
    except ib.FalhaAoInstalar as erro:
        ok("zip com digesto errado é recusado", "RECUSADO" in str(erro), str(erro))
    ok("nada foi instalado quando o zip não confere", not os.path.exists(destino))
    ok("o binário de dentro NUNCA executou (canário limpo)", not os.path.exists(canario))

    # binário certo no zip errado: o digesto do binário também é conferido
    pasta2 = os.path.join(pasta_temp, "digesto-binario")
    os.makedirs(pasta2)
    z2, sha_zip2, _ = pacote_bom(os.path.join(pasta2, "bom"))
    destino2 = os.path.join(pasta2, "instalado")
    try:
        ib.instalar(destino2, url=url_de(z2), sha_zip=sha_zip2, sha_binario="f" * 64,
                    conferir_plataforma_=False)
        ok("binário com digesto errado é recusado", False, "instalou mesmo assim")
    except ib.FalhaAoInstalar as erro:
        ok("binário com digesto errado é recusado", "binário" in str(erro), str(erro))
    ok("meia instalação não fica no destino", not os.path.exists(destino2))


# ── 4. versão/commit diferentes do preso ─────────────────────────────────────────────────────
def teste_versao_diferente():
    for rotulo, kw in [("outra versão", {"versao": "15.99.0"}),
                       ("outro commit", {"ref": "0" * 40})]:
        pasta = os.path.join(pasta_temp, "versao-" + rotulo.replace(" ", "-"))
        os.makedirs(pasta)
        z, sha_zip, sha_bin = pacote_bom(os.path.join(pasta, "bom"), **kw)
        try:
            ib.instalar(os.path.join(pasta, "instalado"), url=url_de(z), sha_zip=sha_zip,
                        sha_binario=sha_bin, conferir_plataforma_=False)
            ok("%s é recusada" % rotulo, False, "instalou mesmo assim")
        except ib.FalhaAoInstalar as erro:
            ok("%s é recusada" % rotulo, "RECUSADO" in str(erro), str(erro))


# ── 5. zip hostil ────────────────────────────────────────────────────────────────────────────
def teste_zip_hostil():
    casos = {
        "entrada com `..`": [("butler", b"x"), ("../../fora.txt", b"mal")],
        "entrada com caminho absoluto": [("butler", b"x"), ("/tmp/fora.txt", b"mal")],
        "link simbólico": [("butler", b"x"), ("atalho", None, "symlink", "/etc/passwd")],
        "zip sem `butler`": [("outro", b"x")],
    }
    for rotulo, membros in casos.items():
        pasta = os.path.join(pasta_temp, "hostil-" + re.sub(r"\W+", "-", rotulo))
        os.makedirs(pasta)
        z = montar_zip(os.path.join(pasta, "pacote.zip"), membros)
        try:
            ib.instalar(os.path.join(pasta, "instalado"), url=url_de(z), sha_zip=sha(z),
                        sha_binario="0" * 64, conferir_plataforma_=False)
            ok("%s é recusado" % rotulo, False, "extraiu mesmo assim")
        except ib.FalhaAoInstalar as erro:
            ok("%s é recusado" % rotulo, "RECUSADO" in str(erro) or "traz" in str(erro), str(erro))
        fora = os.path.join(pasta_temp, "fora.txt")
        ok("%s não escreveu fora do destino" % rotulo, not os.path.exists(fora))


# ── 6. rede: falha clara, nada instalado ────────────────────────────────────────────────────
def teste_rede():
    destino = os.path.join(pasta_temp, "sem-rede", "instalado")
    try:
        ib.instalar(destino, url="file:///nao/existe/butler.zip", conferir_plataforma_=False)
        ok("download impossível falha com mensagem clara", False, "não falhou")
    except ib.FalhaAoInstalar as erro:
        ok("download impossível falha com mensagem clara", "nada instalado" in str(erro), str(erro))
    ok("download impossível não cria destino", not os.path.exists(destino))


# ── 7. plataforma ────────────────────────────────────────────────────────────────────────────
def teste_plataforma():
    original = ib.platform.system, ib.platform.machine
    try:
        ib.platform.system, ib.platform.machine = (lambda: "Darwin"), (lambda: "arm64")
        try:
            ib.conferir_plataforma()
            ok("plataforma diferente do canal é recusada", False, "aceitou Darwin/arm64")
        except ib.FalhaAoInstalar as erro:
            ok("plataforma diferente do canal é recusada", "linux-amd64" in str(erro), str(erro))
    finally:
        ib.platform.system, ib.platform.machine = original


# ── 8. credencial e publicação: fora do escopo, de propósito ─────────────────────────────────
def teste_sem_credencial():
    f = fonte()
    codigo = f.split('"""', 2)[-1]  # docstring nao e comportamento
    ok("nao chama `butler login`", re.search(r'["\']login', codigo) is None)
    ok("nao le variavel de ambiente nenhuma", "environ" not in codigo and "getenv" not in codigo)
    ok("nao chama `butler push`", re.search(r'["\']push', codigo) is None)
    ok("nao fala em publicar ou enviar", not re.search(r"publicar|enviar build", codigo, re.I))
    antes = ib.VERSAO, ib.SHA256_ZIP, ib.URL_BROTH
    os.environ["BUTLER_VERSAO"] = "99.99.99"
    os.environ["SHA256_ZIP"] = "0" * 64
    os.environ["URL_BROTH"] = "https://exemplo.invalido/butler.zip"
    spec.loader.exec_module(ib)
    ok("ambiente nao troca versao, digesto nem URL",
       (ib.VERSAO, ib.SHA256_ZIP, ib.URL_BROTH) == antes)
    for nome in ("BUTLER_VERSAO", "SHA256_ZIP", "URL_BROTH"):
        os.environ.pop(nome, None)


# ── 9. os workflows passam pelo instalador ───────────────────────────────────────────────────
def teste_workflows():
    for nome in ("enviar-itch.yml", "administrar-itch.yml"):
        caminho = os.path.join(RAIZ, ".github", "workflows", nome)
        with open(caminho, encoding="utf-8") as f:
            texto = f.read()
        ok("%s usa o instalador" % nome, "tools/instalar-butler.py --destino" in texto)
        ok("%s não baixa mais LATEST na mão" % nome,
           "LATEST/archive/default" not in texto and "curl -sSL -o /tmp/butler.zip" not in texto)
        ok("%s não faz chmod solto no butler" % nome, "chmod +x /tmp/butler/butler" not in texto)
    # só estes dois instalam: instalar em todo workflow seria espalhar superfície de execução
    instaladores = []
    pasta = os.path.join(RAIZ, ".github", "workflows")
    for nome in sorted(os.listdir(pasta)):
        if nome.endswith((".yml", ".yaml")):
            with open(os.path.join(pasta, nome), encoding="utf-8") as f:
                if "instalar-butler.py" in f.read():
                    instaladores.append(nome)
    ok("a instalação mora SÓ nos dois workflows que precisam dela",
       instaladores == ["administrar-itch.yml", "enviar-itch.yml"], ", ".join(instaladores))


for teste in (teste_pinagem, teste_caminho_feliz, teste_digesto_errado, teste_versao_diferente,
              teste_zip_hostil, teste_rede, teste_plataforma, teste_sem_credencial, teste_workflows):
    teste()

print("\ncontratos do instalador do butler: %d/%d" % (certos, certos + falhas))
sys.exit(1 if falhas else 0)
