#compdef jaiv
# SPDX-License-Identifier: MIT
# zsh completion for jaiv. Copy this file as _jaiv into a directory of your $fpath,
# or source it after compinit.

_jaiv() {
  local -a cmds
  local state
  cmds=(
    'responder:answer a worker without asking'
    'detener:stop a worker without asking'
    'arbol:orchestrator, workers and subagents tree'
    'doctor:show what jaiv detects on this machine'
    'hook:record a Claude Code hook event read from stdin'
    'historial:query the local event history'
  )
  _arguments -C \
    '(- *)'{-h,--help}'[show the help]' \
    '(- *)--version[print the version]' \
    '-m[minutes of activity to show]:minutes: ' \
    '--una[one snapshot, no interaction]' \
    '-g[group by family]' \
    '-z[compact cards]' \
    '-a[accounts view]' \
    '-M[map view]' \
    '-L[lanes view]' \
    '--sin-uso[do not run /usage]' \
    '--solo-lectura[turn r, x and b off]' \
    '--json[this machine'\''s state as JSON]' \
    '1: :->command' \
    '*:: :->args'
  case $state in
    command) (( CURRENT == 2 )) && _describe -t commands 'jaiv command' cmds ;;
    args)
      case $words[1] in
        arbol) _arguments '-w[live view]' '*:hours: ' ;;
        historial)
          _arguments \
            '--desde[sessions since this date]:date (YYYY-MM-DD): ' \
            '--proyecto[only this project folder]:folder:_files -/' \
            '--proveedor[only this provider]:provider: ' \
            '--cuenta[only this account]:account: ' \
            '--comparar[compare sessions]:by:(modelo rol proveedor)' \
            '--dias[days to compare]:days: ' \
            '--arbol[delegation tree of a session]:session id: ' \
            '--uso[plan usage over time]' \
            '--indexar[read all transcripts into the history]' \
            '--reconstruir[rebuild the history from the transcripts]' \
            '--borrar[delete history, with --antes or --todo]' \
            '--antes[delete what is older than this date]:date (YYYY-MM-DD): ' \
            '--todo[delete the whole history]' \
            '--json[print JSON]'
          ;;
      esac
      ;;
  esac
}

if [[ $zsh_eval_context[-1] == loadautofunc ]]; then _jaiv "$@"; else compdef _jaiv jaiv; fi
