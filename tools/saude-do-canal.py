#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Saúde do canal: existe ângulo aprovado contra o histórico REAL?

MOVIDO de tools/testes-redator-video.py em09/12 (ordem do dono): estas
checagens dependem do ESTADO REAL do canal (38 publicações × templates de
título esgotados —590 recusas "título já publicado/quase igual" hoje) e do
relógio (janela9–22), não do código. Rodavam em toda PR e deixavam a
barreira cronicamente vermelha, mascarando regressão de verdade.

Aqui elas viram um CHECK DE SAÚDE próprio (dispatch + cron diário + alerta
ntfy em falha). Os FREIOS de produção (dedup, rotação, portão, recusas com
motivo) continuam integralmente em testes-redator-video.py com fixtures —
nenhum freio foi afrouxado.

Sai0 = canal com escolha publicável; sai1 = canal parado (alerta).
Imprime só booleanos e contagens; nenhum segredo.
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


def main():
    rv = carrega("redator_video_saude", "redator-video.py")
    pp = carrega("portao_publicacao_saude", "portao-publicacao.py")
    kitg = carrega("kit_gameplay_saude", "kit-gameplay.py")
    enviar = carrega("enviar_youtube_saude", "enviar-youtube.py")

    saudaveis = []

    # 1. o redator aprova ALGO contra o histórico real
    real = rv.historico()
    escolha, recusas = rv.escolher("ceifalume", hora_local=10)
    print("saude: publicacoes reais:", len(real))
    print("saude: recusas:", len(recusas))
    print("saude: existe escolha aprovada:", escolha is not None)
    saudaveis.append(escolha is not None)
    if escolha:
        # 1b. a escolha é limpa (não repete título e passa no portão)
        titulo_ok = escolha["titulo"] not in [x["titulo"] for x in real]
        portao_ok = enviar.portao_do_texto(
            {"titulo": escolha["titulo"], "descricao": escolha["descricao"]},
            raiz=RAIZ, hora_local=10)[0] is True
        print("saude: escolha sem titulo repetido:", titulo_ok)
        print("saude: escolha passa no portao:", portao_ok)
        saudaveis.append(titulo_ok and portao_ok)

    # 2. o pipeline real (kit) monta pacote com ângulo/fato
    pacote, erros = kitg.pacote("ceifalume")
    if pacote is None:
        print("saude: kit sem pacote:", erros)
        saudaveis.append(False)
    else:
        fora = rv.hora_local_do_canal() < 9 or rv.hora_local_do_canal() >= 22
        print("saude: kit fora da janela (9-22):", fora)
        if fora:
            # Fora da janela o molde esperado é SEM ângulo — não é doença.
            okj = (pacote.get("angulo") is None
                   and bool(pacote.get("recusas_do_redator")))
            print("saude: fora da janela o kit mantem o molde:", okj)
            saudaveis.append(okj)
        else:
            tem_angulo = (pacote.get("angulo") in
                          {a["id"] for a in rv.ANGULOS}
                          or bool(pacote.get("fato")))
            print("saude: kit com angulo aprovado:", tem_angulo)
            saudaveis.append(tem_angulo)
            if pacote.get("fato"):
                fato_ok = pacote.get("fato") in {
                    x["id"] for x in rv.fatos_da_casa()}
                print("saude: kit declara fato existente:", fato_ok)
                saudaveis.append(fato_ok)

    saudavel = all(saudaveis)
    print("saude: canal saudavel:", saudavel)
    return 0 if saudavel else 1


if __name__ == "__main__":
    sys.exit(main())
