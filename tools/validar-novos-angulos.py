#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Valida candidatos de NOVOS ângulos/títulos SEM enfraquecer dedup (11/12).

Diagnóstico (09–11/12): o canal tem38 publicações e os3 bloqueios do
portão são: (1) título EXATO já publicado (templates base esgotados);
(2) título ≥0,85 de semelhança (TITULO_SEMELHANCA_MAXIMA); (3) descrição
≥0,62 (SEMELHANCA_MAXIMA). Solução = novos títulos/descrições do DONO —
NUNCA mexer nos limiares.

Uso:
  python3 tools/validar-novos-angulos.py 'Título candidato' ['outro título' ...]
  python3 tools/validar-novos-angulos.py --arquivo lista.txt   # um por linha

Imprime a maior semelhança contra as publicações reais e o veredito.
Nada é publicado; nenhum limiar é alterado.
"""
import importlib.util
import os
import sys

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def carrega(nome, arquivo):
    spec = importlib.util.spec_from_file_location(
        nome, os.path.join(RAIZ, "tools", arquivo))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    if argv[1] == "--arquivo":
        if len(argv) < 3:
            print("falta o arquivo")
            return 2
        with open(argv[2], encoding="utf-8") as f:
            candidatos = [l.strip() for l in f if l.strip() and not l.startswith("#")]
    else:
        candidatos = [a for a in argv[1:] if a.strip()]

    pp = carrega("pp_valida", "portao-publicacao.py")
    rv = carrega("rv_valida", "redator-video.py")
    publicados = [x["titulo"] for x in rv.historico()]
    print("publicações reais:", len(publicados))
    print("limiares do portão (NÃO alterados): título < %.2f · texto < %.2f"
          % (pp.TITULO_SEMELHANCA_MAXIMA, pp.SEMELHANCA_MAXIMA))
    reprovados = 0
    for t in candidatos:
        pior = max((pp.semelhanca_de_texto(t, p) for p in publicados), default=0.0)
        passa = pior < pp.TITULO_SEMELHANCA_MAXIMA
        reprovados += 0 if passa else 1
        print("%s %.3f — %s" % ("PASSA" if passa else "REPROVA", pior, t[:70]))
    print("reprovados:", reprovados, "de", len(candidatos))
    return 1 if reprovados else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
