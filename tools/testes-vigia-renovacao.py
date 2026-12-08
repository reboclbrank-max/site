#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Vigia da ausência de renovação: limiares, sinais, alerta e limites.

Prova (offline, fakes de API, sem segredos):
  1. limiares: run95h = ok, run97h = ausência; cofre3d = ok, cofre6d = ausência;
  2. sem run success NUNCA = ausência (sinal A obrigatório);
  3. simular_ausencia força o caminho mesmo com tudo verde;
  4. ntfy: aceite (200/201) ≠ recebimento comprovado — a limitação é impressa;
  5. falha de LEITURA ≠ ausência (mensagem própria, run vermelho);
  6. contrato do workflow: cron diário, dispatch com input, actions: read,
     sem segredo em texto, script referenciado.
"""
import datetime
import importlib.util
import json
import pathlib
import sys

RAIZ = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "vigia_renovacao", RAIZ / "tools" / "vigia-renovacao.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

resultados = []


def checar(nome, condicao, detalhe=""):
    ok = bool(condicao)
    resultados.append(ok)
    print(("PASS — " if ok else "FALHOU — ") + nome + ("" if ok else f" | {detalhe}"))


# --- limiares de idade ---
checar("limiar: run de95h está dentro da janela", mod.LIMITE_RUN_H == 96 and 95 < mod.LIMITE_RUN_H)
checar("limiar: run de97h excede a janela", 97 > mod.LIMITE_RUN_H)
checar("limiar: cofre de3d ok,6d ausência",
       3 <= mod.LIMITE_COFRE_D and 6 > mod.LIMITE_COFRE_D)

# --- idade_horas ---
agora = datetime.datetime.now(datetime.timezone.utc)
iso = (agora - datetime.timedelta(hours=10)).isoformat().replace("+00:00", "Z")
checar("idade_horas:10h atrás≈10", abs(mod.idade_horas(iso) - 10) < 0.1)
checar("idade_horas: lixo devolve None", mod.idade_horas("nao-e-data") is None)

# --- sinais com fakes ---
_estado = {"runs": None, "cofre": None, "ntfy": []}


def _fake_http(url, headers=None, timeout=30):
    if "actions/workflows" in url:
        if _estado["runs"] is None:
            return {}, 404
        return {"workflow_runs": _estado["runs"]}, 200
    if "cofare.json" in url:
        if _estado["cofre"] is None:
            return {}, 404
        import base64
        return {"content": base64.b64encode(
            json.dumps(_estado["cofre"]).encode()).decode()}, 200
    return {}, 0


def _fake_ntfy(topico, titulo, mensagem):
    _estado["ntfy"].append((titulo, mensagem))
    return True, 200


mod._http = _fake_http
_publicar_real = mod.publicar_ntfy   # guarda a real p/ os testes de ntfy abaixo
mod.publicar_ntfy = _fake_ntfy

def iso_h(h):
    return (agora - datetime.timedelta(hours=h)).isoformat().replace("+00:00", "Z")


# A: run success de10h + cofre de1d → sem ausência
_estado["runs"] = [{"updated_at": iso_h(10)}]
_estado["cofre"] = {"threads": {"atualizado":
                    (agora - datetime.timedelta(days=1)).strftime("%d/%m/%Y")}}
import os
os.environ.pop("SIMULAR_AUSENCIA", None)
rc = mod.main()
checar("sinais verdes → rc0 (não há ausência)", rc == 0, rc)

# A: run de97h → ausência
_estado["runs"] = [{"updated_at": iso_h(97)}]
rc = mod.main()
checar("run success de97h → ausência (rc1)", rc == 1, rc)

# B: cofre de6d (run verde) → ausência
_estado["runs"] = [{"updated_at": iso_h(10)}]
_estado["cofre"] = {"threads": {"atualizado":
                    (agora - datetime.timedelta(days=6)).strftime("%d/%m/%Y")}}
rc = mod.main()
checar("cofre de6d → ausência (rc1)", rc == 1, rc)

# sem run success (404) → ausência
_estado["runs"] = None
rc = mod.main()
checar("sem run success → ausência (rc1)", rc == 1, rc)

# simular com tudo verde → ausência
_estado["runs"] = [{"updated_at": iso_h(10)}]
_estado["cofre"] = {"threads": {"atualizado":
                    (agora - datetime.timedelta(days=1)).strftime("%d/%m/%Y")}}
os.environ["SIMULAR_AUSENCIA"] = "true"
rc = mod.main()
checar("simular_ausencia força ausência mesmo verde (rc1)", rc == 1, rc)
os.environ.pop("SIMULAR_AUSENCIA", None)

# alerta publicado e limitação impressa
checar("alerta ntfy publicado no caminho de ausência", len(_estado["ntfy"]) >= 4)

# falha de LEITURA ≠ ausência (mensagem própria)
_estado["runs"] = [{"updated_at": iso_h(10)}]
_estado["cofre"] = None          # B ilegível (404)
_estado["ntfy"] = []
rc = mod.main()
checar("falha de leitura: rc1 com motivo próprio", rc == 1, rc)
checar("falha de leitura: avisa que NÃO é ausência",
       any("NÃO é ausência" in m for _t, m in _estado["ntfy"]))

# ntfy REAL: aceite vs recusa (fakando o urlopen do ntfy)
mod.publicar_ntfy = _publicar_real
_urlopen_real = mod.urllib.request.urlopen


class _Resp:
    status = 200
    def read(self):
        return b"{}"


def _ntfy_ok(req, timeout=30):
    return _Resp()


mod.urllib.request.urlopen = _ntfy_ok
aceou, code = mod.publicar_ntfy("topico-fake", "t", "m")
checar("ntfy aceite HTTP200 → aceou True", aceou is True and code == 200)


def _ntfy_recusa(req, timeout=30):
    import urllib.error
    raise urllib.error.HTTPError(req.full_url, 403, "negado", {}, None)


mod.urllib.request.urlopen = _ntfy_recusa
aceou, code = mod.publicar_ntfy("topico-fake", "t", "m")
checar("ntfy recusado (403) → aceou False", aceou is False and code == 403)
mod.urllib.request.urlopen = _urlopen_real

# sem tópico configurado → não tenta rede
aceou, code = mod.publicar_ntfy("", "t", "m")
checar("sem tópico → nada enviado (aceou False, HTTP0)",
       aceou is False and code == 0)

# --- contrato do workflow ---
wf = (RAIZ / ".github" / "workflows" / "vigia-renovacao.yml").read_text(encoding="utf-8")
checar("workflow existe com cron diário", "cron: '47 6 * * *'" in wf)
checar("workflow aceita dispatch com simular_ausencia",
       "workflow_dispatch" in wf and "simular_ausencia" in wf)
checar("workflow pede permissions actions: read", "actions: read" in wf)
checar("workflow não tem segredo em texto claro",
       "ntfy.sh" not in wf and "ghp_" not in wf)
checar("workflow chama o script vigia", "tools/vigia-renovacao.py" in wf)
checar("workflow registra RUN_ID (rastreio do alerta)", "RUN_ID" in wf)

falhas = [i for i, ok in enumerate(resultados) if not ok]
print(f"\n{len(resultados) - len(falhas)}/{len(resultados)} checks passaram")
sys.exit(1 if falhas else 0)
