#!/usr/bin/env bash
# entrar-no-main.sh — põe o commit local no main sem depender de rebase limpo.
#
# POR QUE EXISTE (medido em 31/10/2026): sete workflows escrevem no main, cada um com o seu
# laço "rebase e tenta de novo". Rebase é a ferramenta errada quando os dois lados REGERAM o
# mesmo arquivo: marketing.html, publicacoes.json, posts/log.md saem diferentes a cada run, e o
# rebase para em conflito todas as vezes. Foi assim que o ciclo das 21h ficou vermelho duas
# vezes seguidas (runs 41128039668 e 41128399021 — "3 tentativas e o ciclo não entrou no main"),
# com o log do ciclo preso dentro do run.
#
# O que ele faz, em ordem, por tentativa:
#   1. fetch origin main;
#   2. tenta rebase — caminho barato, quando não há conflito;
#   3. se o rebase parar em conflito, desfaz e faz MERGE. Conflito em arquivo GERADO é resolvido
#      pelo próprio gerador: fica a versão do main e, logo depois, $GERAR reescreve o arquivo a
#      partir da fonte (posts/, docs/). Arquivo gerado não tem informação própria — quem tem é a
#      fonte dele;
#   4. conflito em arquivo que NÃO é gerado (código, workflow, documento escrito à mão) NÃO é
#      resolvido no chute: o merge é desfeito e o script sai com 1 dizendo qual arquivo é.
#
# Uso:
#   tools/entrar-no-main.sh "motivo do commit"
# Variáveis:
#   GERAR="python3 tools/melhorias.py && python3 tools/publicacoes.py"   (opcional)
#   TENTATIVAS=6                                                         (opcional)
set -uo pipefail

MOTIVO="${1:-artefatos da casa}"
TENTATIVAS="${TENTATIVAS:-6}"
: "${GERAR:=}"

# Só estes caminhos podem ser resolvidos automaticamente, porque são SAÍDA de gerador.
GERADOS='^(marketing\.html|melhorias\.html|publicacoes\.html|posts/publicacoes\.json|docs/PUBLICACOES\.md|O-QUE-ACONTECE\.md)$'
DIR_SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

log() { echo "  [$MOTIVO] $*"; }

# O motivo do push recusado precisa APARECER. Sem isto o script dizia "push recusado" seis
# vezes e escondia a causa (credencial, proteção de branch, rede) — que é o mesmo falso-verde
# que a rodada 122 caçou no `| tee`.
#
# DIAGNÓSTICO POR CATEGORIA, SEM ECO DE stderr (10/12/2026). A primeira versão deste conserto
# (mesmo dia) classificava a causa e ainda ecoava até 3 linhas do stderr DEPOIS de passar por uma
# função de redação por padrões. Isso não se sustenta: redação por padrão garante o formato que ela
# conhece, não o segredo que ninguém previu — e um único caso fora do padrão põe credencial no log
# público. Medido no run 48544471873 (10/12 12:20Z): seis recusas seguidas do pulso com o main
# QUIETO entre 12:20:30 e 12:40, e o log dizia só "concorrência/rejeição".
#
# Agora o log NUNCA recebe trecho do stderr. `classificar` devolve uma CATEGORIA fechada e
# `mensagem_da_causa` devolve uma frase PREDEFINIDA para ela. O stderr é lido, comparado e
# descartado — nada arbitrário sai daqui.
classificar() {
  local s="$1"
  if printf '%s' "$s" | grep -qiE 'GH006|protected branch'; then
    echo "protecao-branch"
  elif printf '%s' "$s" | grep -qiE 'GH009|PUSH PROTECTION|push cannot contain secrets|secret scanning'; then
    # O GitHub manda GH013 também neste caso, mas a causa é OUTRA: há credencial no commit. Sem esta
    # linha o log diria "ruleset/assinatura" e a casa procuraria no lugar errado (10/12/2026).
    echo "protecao-segredo"
  elif printf '%s' "$s" | grep -qiE 'GH013|repository rule'; then
    echo "regra-repositorio"
  elif printf '%s' "$s" | grep -qiE 'shallow update not allowed'; then
    echo "clone-raso"
  elif printf '%s' "$s" | grep -qiE 'non-fast-forward|fetch first'; then
    echo "corrida"
  elif printf '%s' "$s" | grep -qiE 'authentication|permission|denied|403|401|could not read Username|invalid username or password'; then
    echo "permissao-credencial"
  elif printf '%s' "$s" | grep -qiE '413|pack exceeds|too large|exceeds the maximum'; then
    echo "tamanho"
  elif printf '%s' "$s" | grep -qiE 'timed out|could not resolve host|failed to connect|could not connect|connection reset|connection refused|RPC failed|early EOF|remote end hung up|network is unreachable'; then
    echo "rede-transporte"
  elif printf '%s' "$s" | grep -qiE 'remote rejected|push declined'; then
    echo "recusa-sem-marca"
  else
    echo "nao-classificada"
  fi
}

# Frases fechadas. Nenhuma delas é construída com pedaço do stderr: são constantes do arquivo.
mensagem_da_causa() {
  case "$1" in
    protecao-branch)       echo "a proteção de branch do repositório recusou o push (regra do repositório, não corrida)" ;;
    protecao-segredo)      echo "a proteção de segredo do repositório recusou o push: há credencial no commit — não é corrida, não adianta repetir; a credencial sai do commit e é trocada" ;;
    regra-repositorio)     echo "uma regra de repositório recusou o push (ruleset/assinatura, não corrida)" ;;
    clone-raso)            echo "o clone raso não tem histórico suficiente para este push" ;;
    corrida)               echo "corrida: o main andou entre o fetch e o push" ;;
    permissao-credencial)  echo "permissão/credencial: o token desta execução não pode escrever no main" ;;
    tamanho)               echo "tamanho: o pacote do push passou do limite do servidor" ;;
    rede-transporte)       echo "rede/transporte: a conexão com o servidor caiu ou não foi possível" ;;
    recusa-sem-marca)      echo "o servidor recusou o push sem marca conhecida" ;;
    *)                     echo "recusa não classificada" ;;
  esac
}

empurrar() {
  local saida motivo
  saida=$(git push -q origin HEAD:main 2>&1) && return 0
  motivo=$(classificar "$saida")
  # O stderr morre aqui: o log recebe categoria + frase predefinida, nunca trecho arbitrário.
  log "push recusado: $(mensagem_da_causa "$motivo")"
  log "categoria: $motivo"
  return 1
}

# DEFEITO CONHECIDO DA CASA: sem user.name/user.email o `git commit` morre com "empty ident
# name" — e aqui isso apareceria como "push recusado", escondendo a causa. Se o workflow não
# configurou identidade, o script configura uma, em vez de falhar por motivo invisível.
# (10/12/2026: esta guarda foi apagada sem querer numa edição do bloco de diagnóstico acima e o
# `git rebase` passou a falhar com "empty ident name" em todo repositório sem identidade — o
# contrato `testes-entrar-no-main` pegou. Ela mora AQUI de propósito, depois das funções e antes
# de qualquer comando de git do laço.)
[ -n "$(git config user.name || true)" ] || git config user.name "casa-rebocl"
[ -n "$(git config user.email || true)" ] || git config user.email "casa@rebocl.local"

# Entradas de diagnóstico, usadas por tools/testes-push-diagnostico.py. Nenhuma delas empurra nada
# e nenhuma imprime stderr: `--classificar` devolve a categoria, `--mensagem` a frase predefinida.
case "${1:-}" in
  --classificar) printf '%s\n' "$(classificar "${2:-}")"; exit 0 ;;
  --mensagem) printf '%s\n' "$(mensagem_da_causa "${2:-}")"; exit 0 ;;
esac

regerar() {
  [ -z "$GERAR" ] && return 0
  log "regerando saídas"
  bash -c "$GERAR" >/dev/null 2>&1 || { log "gerador falhou; não publico como sucesso"; return 1; }
  git add -u >/dev/null 2>&1
}

commit_do_merge() {
  if git rev-parse -q --verify MERGE_HEAD >/dev/null 2>&1; then
    git commit -q --no-edit >/dev/null 2>&1
  elif ! git diff --cached --quiet; then
    git commit -q -m "$MOTIVO: estado conciliado" >/dev/null 2>&1
  else
    return 0
  fi
}

resolver_conflitos() {
  local sobra="" f
  while IFS= read -r f; do
    [ -z "$f" ] && continue
    if printf '%s' "$f" | grep -Eq "$GERADOS" && [ -n "$GERAR" ]; then
      git checkout --theirs -- "$f" >/dev/null 2>&1 && git add -- "$f" || return 1
      log "saída regenerável: $f; gerador obrigatório antes do push"
    elif python3 "$DIR_SCRIPT/conciliar-estado.py" "$f" >/dev/null 2>&1; then
      git add -- "$f" || return 1
      log "estado conciliado sem descartar alterações: $f"
    else
      sobra="$sobra $f"
    fi
  done < <(git diff --name-only --diff-filter=U)
  SOBRA="$sobra"
  [ -z "$sobra" ]
}

SOBRA=""
for n in $(seq 1 "$TENTATIVAS"); do
  # O FETCH TAMBÉM PODE VAZAR (10/12/2026, medido neste contrato): com a URL do remoto contendo
  # credencial, o erro do `git fetch` sai no stderr do processo — e ia direto para o log do run,
  # sem passar por classificador nenhum. Aqui ele é capturado e vira categoria + frase predefinida,
  # como o push.
  if ! saida_fetch=$(git fetch -q origin main 2>&1); then
    motivo_fetch=$(classificar "$saida_fetch")
    log "fetch falhou (tentativa $n): $(mensagem_da_causa "$motivo_fetch")"
    log "categoria: $motivo_fetch"
    sleep $((n * 3)); continue
  fi

  # 1. caminho barato: rebase sem conflito
  if git rebase -q origin/main >/dev/null 2>&1; then
    regerar || { git merge --abort >/dev/null 2>&1 || true; exit 1; }
    git commit -q --amend --no-edit >/dev/null 2>&1 || exit 1
    if empurrar; then
      log "no main por rebase (tentativa $n)"; exit 0
    fi
    log "push recusado depois do rebase (tentativa $n)"
    sleep $((n * 3)); continue
  fi
  git rebase --abort >/dev/null 2>&1 || true

  # 2. merge: resolve gerado, reescreve pela fonte, recusa o resto
  if git merge --no-edit origin/main >/dev/null 2>&1; then
    regerar || { git merge --abort >/dev/null 2>&1 || true; exit 1; }
    commit_do_merge || { git merge --abort >/dev/null 2>&1 || true; exit 1; }
    if empurrar; then
      log "no main por merge (tentativa $n)"; exit 0
    fi
    log "push recusado depois do merge (tentativa $n)"
  elif resolver_conflitos; then
    regerar || { git merge --abort >/dev/null 2>&1 || true; exit 1; }
    commit_do_merge || { git merge --abort >/dev/null 2>&1 || true; exit 1; }
    if empurrar; then
      log "no main por merge resolvido nos gerados (tentativa $n)"; exit 0
    fi
    log "push recusado depois do merge resolvido (tentativa $n)"
  else
    log "conflito em arquivo que NÃO é gerado:$SOBRA — não sobrescrevo; desfaço o merge"
    git merge --abort >/dev/null 2>&1 || true
    exit 1
  fi
  sleep $((n * 3))
done

log "não entrou no main em $TENTATIVAS tentativas"
exit 1
