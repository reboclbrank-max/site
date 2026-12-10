#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""instalar-butler.py — instala o butler do itch com VERSÃO IDENTIFICADA e DIGESTO CONFERIDO.

POR QUE EXISTE (10/12/2026). Os dois workflows que precisam do butler (`enviar-itch` e
`administrar-itch`) instalavam assim:

    curl -sSL -o /tmp/butler.zip ".../linux-amd64/LATEST/archive/default"
    unzip -q ... ; chmod +x ... ; butler version

Três furos, todos medidos:

  1. `LATEST` NÃO É VERSÃO. O binário que roda hoje não é o que rodou ontem: uma publicação nova
     do itch troca o butler debaixo do workflow, sem commit, sem registro e sem como reproduzir o
     run que deu errado. "Funcionou na terça" não vira prova de nada.
  2. NADA CONFERIA O DOWNLOAD. O arquivo vinha por TLS e ia direto para execução. Comprometer o
     CDN, um proxy ou a resolução de nome era o bastante para executar outro binário com a chave
     do itch no ambiente — a chave é passada ao butler por `BUTLER_API_KEY`/arquivo de identidade.
  3. O ZIP ERA EXTRAÍDO SEM OLHAR O CONTEÚDO. `unzip` de um arquivo não verificado escreve onde o
     arquivo mandar (caminho absoluto, `..`).

O que este script faz, na ordem, e sem tocar em credencial nenhuma:

  * baixa de URL **fixa e versionada** (broth, canal oficial de automação do itch);
  * confere o **sha256 do zip** contra o valor preso neste arquivo — antes de extrair;
  * extrai num diretório temporário, recusando entrada com caminho absoluto ou `..`;
  * confere o **sha256 do binário** extraído, marca +x e roda `butler version`;
  * exige que a versão E o commit de referência sejam os presos aqui.

Qualquer divergência: **falha fechado**, mensagem clara, nada instalado, nada executado.

PROCEDÊNCIA DOS VALORES PRESOS (auditado em 10/12/2026, não é chute):

  * `VERSAO`/`REF` foram lidos do próprio `butler version` do binário baixado;
  * `SHA256_ZIP` é o do arquivo servido por broth para esta versão;
  * `SHA256_BINARIO` coincide **byte a byte** com o `butler` de dentro do ativo publicado em
    github.com/itchio/butler/releases/tag/v15.32.0 — duas fontes independentes concordando no
    binário (os zips são empacotados diferente: broth vem plano, o do GitHub vem em `linux-amd64/`;
    por isso o digest do zip difere e o do binário não). O ativo do GitHub ainda declara o sha256
    do zip (`5db7b053…`), que confere com o arquivo baixado de lá. Quem quiser reverificar sem
    instalar: `--auditar`.

O QUE ELE NÃO FAZ: não faz `butler login`, não lê `ITCH_API_KEY(S)`, não chama `butler push`, não
escreve em arquivo versionado. Instalação e credencial são coisas separadas de propósito.

Uso:
    python3 tools/instalar-butler.py --destino /tmp/butler      # imprime o caminho do binário
    python3 tools/instalar-butler.py --conferir /tmp/butler/butler
    python3 tools/instalar-butler.py --auditar                  # baixa e compara com o GitHub, sem instalar

Só faz sentido em Linux x86_64 (o canal publicado é `linux-amd64`). Em outra plataforma ele diz
isso e sai com 1 — melhor do que instalar um binário que não é o do ambiente.
"""
import argparse
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

CANAL = "linux-amd64"
VERSAO = "15.32.0"
REF = "336f95416289de8fd17589000d48de5526c1a8f2"
SHA256_ZIP = "2335971394ef6596f95ded0833e85ee28755e13761716ef4c91d6b11f69162f5"
SHA256_BINARIO = "85ee65c71b59412a83d83bf332faab62c2c38f0ed569c9b13dadadf9823c7129"

URL_BROTH = "https://broth.itch.zone/butler/%s/%s/archive/default" % (CANAL, VERSAO)
URL_GITHUB = "https://github.com/itchio/butler/releases/download/v%s/butler-%s.zip" % (VERSAO, CANAL)
API_GITHUB = "https://api.github.com/repos/itchio/butler/releases/tags/v%s" % VERSAO

PASTA_TEMP_PREFIXO = "butler-"


class FalhaAoInstalar(Exception):
    """Recusa declarada: mensagem pronta para o log, sem fragmento de conteúdo baixado."""


def falar(texto):
    """Mensagem para humano vai no stderr; stdout carrega SÓ o caminho (uso em $(...))."""
    print(texto, file=sys.stderr)


def sha256_de_arquivo(caminho):
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def baixar(url, destino, tentativas=3, timeout=90):
    """Baixa para `destino`. Devolve bytes gravados. Erro de rede vira FalhaAoInstalar."""
    ultimo = None
    for tentativa in range(1, tentativas + 1):
        try:
            pedido = urllib.request.Request(url, headers={"User-Agent": "casa-rebocl/instalar-butler"})
            with urllib.request.urlopen(pedido, timeout=timeout) as resposta:
                codigo = getattr(resposta, "status", None)  # file:// não devolve status
                if codigo not in (None, 200):
                    raise FalhaAoInstalar("download respondeu HTTP %s" % resposta.status)
                total = 0
                with open(destino, "wb") as saida:
                    for bloco in iter(lambda: resposta.read(1 << 20), b""):
                        saida.write(bloco)
                        total += len(bloco)
                if total == 0:
                    raise FalhaAoInstalar("download veio vazio (0 byte)")
                return total
        except FalhaAoInstalar:
            raise
        except Exception as erro:  # rede, DNS, TLS, timeout
            ultimo = erro
            falar("· tentativa %d/%d de download falhou: %s" % (tentativa, tentativas, type(erro).__name__))
    raise FalhaAoInstalar("não foi possível baixar (%s) — nada instalado" % type(ultimo).__name__)


def conferir_digesto(caminho, esperado, rotulo):
    obtido = sha256_de_arquivo(caminho)
    if obtido != esperado:
        raise FalhaAoInstalar(
            "%s não confere: esperado %s, obtido %s — RECUSADO, nada foi instalado"
            % (rotulo, esperado[:16] + "…", obtido[:16] + "…"))
    return obtido


def extrair_seguro(caminho_zip, destino):
    """Extrai recusando caminho absoluto, `..` e link simbólico. Devolve os nomes extraídos."""
    extraidos = []
    with zipfile.ZipFile(caminho_zip) as z:
        for info in z.infolist():
            nome = info.filename
            if nome.startswith("/") or "\\" in nome or ".." in nome.split("/"):
                raise FalhaAoInstalar("entrada suspeita no zip (%r) — RECUSADO" % nome[:40])
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise FalhaAoInstalar("zip traz link simbólico (%r) — RECUSADO" % nome[:40])
            if nome.endswith("/"):
                os.makedirs(os.path.join(destino, nome), exist_ok=True)
                continue
            alvo = os.path.join(destino, nome)
            os.makedirs(os.path.dirname(alvo), exist_ok=True) if os.path.dirname(alvo) else None
            with z.open(info) as origem, open(alvo, "wb") as saida:
                shutil.copyfileobj(origem, saida)
            extraidos.append(nome)
    if not extraidos:
        raise FalhaAoInstalar("zip não trouxe arquivo nenhum — RECUSADO")
    return extraidos


def versao_do_binario(caminho):
    """Roda `butler version` (não toca a rede, não usa credencial) e devolve a linha."""
    try:
        saida = subprocess.run([caminho, "version"], capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        raise FalhaAoInstalar("o binário extraído não executa neste ambiente")
    except subprocess.TimeoutExpired:
        raise FalhaAoInstalar("`butler version` não respondeu em 60s")
    if saida.returncode != 0:
        raise FalhaAoInstalar("`butler version` saiu com código %d" % saida.returncode)
    return (saida.stdout or saida.stderr or "").strip().splitlines()[0] if (saida.stdout or saida.stderr) else ""


def conferir_versao(linha):
    """Exige versão E commit de referência; devolve a linha para o log."""
    achou_versao = re.search(r"v?(\d+\.\d+\.\d+)", linha or "")
    achou_ref = re.search(r"ref ([0-9a-f]{7,40})", linha or "")
    if not achou_versao or achou_versao.group(1) != VERSAO:
        raise FalhaAoInstalar(
            "versão instalada não é a presa (%s): %r — RECUSADO" % (VERSAO, (linha or "")[:80]))
    if not achou_ref or not REF.startswith(achou_ref.group(1)):
        raise FalhaAoInstalar(
            "commit de referência não é o preso (%s…): %r — RECUSADO" % (REF[:8], (linha or "")[:80]))
    return linha


def conferir_plataforma():
    sistema, maquina = platform.system().lower(), platform.machine().lower()
    if sistema != "linux" or maquina not in ("x86_64", "amd64"):
        raise FalhaAoInstalar(
            "esta instalação é para linux-amd64 (ambiente é %s/%s) — o binário preso não serve aqui"
            % (sistema, maquina))


def instalar(destino, url=URL_BROTH, sha_zip=SHA256_ZIP, sha_binario=SHA256_BINARIO,
             conferir_plataforma_=True):
    """Instala em `destino` e devolve o caminho do executável. Tudo errado aqui = nada instalado."""
    if conferir_plataforma_:
        conferir_plataforma()
    destino = os.path.abspath(destino)
    criado = not os.path.isdir(destino)
    trabalho = tempfile.mkdtemp(prefix=PASTA_TEMP_PREFIXO)
    try:
        zip_local = os.path.join(trabalho, "butler.zip")
        falar("· baixando butler %s de %s" % (VERSAO, url))
        tamanho = baixar(url, zip_local)
        falar("· %d bytes baixados; conferindo sha256 do zip" % tamanho)
        conferir_digesto(zip_local, sha_zip, "sha256 do zip")

        extraidos = extrair_seguro(zip_local, trabalho)
        if "butler" not in extraidos:
            raise FalhaAoInstalar("zip não traz o executável `butler` (trouxe: %s)" % ", ".join(extraidos[:4]))
        binario_temp = os.path.join(trabalho, "butler")
        conferir_digesto(binario_temp, sha_binario, "sha256 do binário")
        os.chmod(binario_temp, 0o755)

        linha = conferir_versao(versao_do_binario(binario_temp))
        falar("· binário confere: %s" % linha)

        os.makedirs(destino, exist_ok=True)
        for nome in extraidos:  # inclui 7z.so e libc7zip.so, que o butler usa quando existem
            origem = os.path.join(trabalho, nome)
            alvo = os.path.join(destino, nome)
            os.makedirs(os.path.dirname(alvo), exist_ok=True) if os.path.dirname(alvo) else None
            shutil.copyfile(origem, alvo)
            os.chmod(alvo, 0o755 if nome == "butler" else 0o644)
        final = os.path.join(destino, "butler")
        # O binário no destino é conferido DE NOVO: cópia truncada é falha silenciosa clássica.
        conferir_digesto(final, sha_binario, "sha256 do binário instalado")
        return final
    except Exception:
        # Falha fechado: não deixa meia instalação para trás.
        if criado and os.path.isdir(destino):
            shutil.rmtree(destino, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(trabalho, ignore_errors=True)


def conferir_instalacao(caminho, sha_binario=SHA256_BINARIO):
    """Verifica uma instalação existente, offline: digesto + versão + ref."""
    if not os.path.exists(caminho):
        raise FalhaAoInstalar("não existe butler em %s" % caminho)
    conferir_digesto(caminho, sha_binario, "sha256 do binário instalado")
    if not os.access(caminho, os.X_OK):
        raise FalhaAoInstalar("o binário existe mas não é executável")
    return conferir_versao(versao_do_binario(caminho))


def auditar():
    """Compara o arquivo de broth com o ativo do GitHub — sem instalar nada.

    Serve para reverificar a procedência dos valores presos sem confiar neste arquivo: o ativo
    do GitHub é publicado com o sha256 declarado na API, e o `butler` de dentro dele tem de ser o
    MESMO binário (byte a byte) que o preso aqui.
    """
    trabalho = tempfile.mkdtemp(prefix=PASTA_TEMP_PREFIXO)
    try:
        relatorio = {"versao": VERSAO, "ref": REF}
        de_broth = os.path.join(trabalho, "brotha.zip")
        baixar(URL_BROTH, de_broth)
        relatorio["zip_broth_sha256"] = sha256_de_arquivo(de_broth)
        relatorio["zip_broth_confere"] = relatorio["zip_broth_sha256"] == SHA256_ZIP

        de_github = os.path.join(trabalho, "github.zip")
        baixar(URL_GITHUB, de_github)
        relatorio["zip_github_sha256"] = sha256_de_arquivo(de_github)

        declarado = None
        try:
            pedido = urllib.request.Request(API_GITHUB, headers={"User-Agent": "casa-rebocl/instalar-butler"})
            with urllib.request.urlopen(pedido, timeout=60) as resposta:
                for ativo in json.loads(resposta.read().decode("utf-8")).get("assets", []):
                    if ativo.get("name") == "butler-%s.zip" % CANAL:
                        declarado = (ativo.get("digest") or "").split(":")[-1] or None
        except Exception as erro:
            relatorio["github_api_erro"] = type(erro).__name__
        relatorio["zip_github_declarado"] = declarado
        relatorio["zip_github_confere"] = bool(declarado) and declarado == relatorio["zip_github_sha256"]

        pasta_broth = os.path.join(trabalho, "broth")
        pasta_github = os.path.join(trabalho, "github")
        os.makedirs(pasta_broth)
        os.makedirs(pasta_github)
        extrair_seguro(de_broth, pasta_broth)
        extrair_seguro(de_github, pasta_github)
        dentro_do_github = os.path.join(pasta_github, CANAL, "butler")
        binario_broth = os.path.join(pasta_broth, "butler")
        relatorio["binario_broth_sha256"] = sha256_de_arquivo(binario_broth)
        relatorio["binario_github_sha256"] = (sha256_de_arquivo(dentro_do_github)
                                              if os.path.exists(dentro_do_github) else None)
        relatorio["binario_confere_entre_fontes"] = (relatorio["binario_broth_sha256"]
                                                    == relatorio["binario_github_sha256"])
        relatorio["binario_confere_com_o_preso"] = (relatorio["binario_broth_sha256"] == SHA256_BINARIO)
        relatorio["ok"] = all([relatorio["zip_broth_confere"], relatorio["binario_confere_entre_fontes"],
                               relatorio["binario_confere_com_o_preso"]])
        return relatorio
    finally:
        shutil.rmtree(trabalho, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description="instala butler %s com digesto conferido" % VERSAO)
    ap.add_argument("--destino", default=None, help="pasta onde instalar (padrão: temporária)")
    ap.add_argument("--conferir", default=None, metavar="BUTLER", help="confere uma instalação existente")
    ap.add_argument("--auditar", action="store_true", help="compara broth com o ativo do GitHub, sem instalar")
    argumentos = ap.parse_args(argv)
    try:
        if argumentos.auditar:
            relatorio = auditar()
            print(json.dumps(relatorio, indent=1, ensure_ascii=False))
            return 0 if relatorio["ok"] else 1
        if argumentos.conferir:
            falar("· conferindo %s" % argumentos.conferir)
            falar("· confere: %s" % conferir_instalacao(argumentos.conferir))
            print(argumentos.conferir)
            return 0
        destino = argumentos.destino or os.path.join(tempfile.mkdtemp(prefix=PASTA_TEMP_PREFIXO), "butler")
        caminho = instalar(destino)
        falar("· instalado em %s" % caminho)
        print(caminho)
        return 0
    except FalhaAoInstalar as erro:
        falar("RECUSADO: %s" % erro)
        return 1


if __name__ == "__main__":
    sys.exit(main())
