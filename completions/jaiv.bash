# bash completion for jaiv. Source it, or put it in a bash-completion directory.
# SPDX-License-Identifier: MIT
_jaiv() {
    local cur=${COMP_WORDS[COMP_CWORD]}
    local prev=${COMP_WORDS[COMP_CWORD-1]}
    local cmds="responder detener arbol doctor hook"
    local flags="-h --help --version -m --una -g -z -a -M -L --sin-uso --solo-lectura --json"
    COMPREPLY=()
    if [ "$COMP_CWORD" -eq 1 ]; then
        COMPREPLY=($(compgen -W "$cmds $flags" -- "$cur"))
        return 0
    fi
    case ${COMP_WORDS[1]} in
        arbol)
            [ "$prev" = -w ] || COMPREPLY=($(compgen -W "-w" -- "$cur"))
            ;;
        responder | detener | doctor | hook) ;;
        *)
            [ "$prev" = -m ] || COMPREPLY=($(compgen -W "$flags" -- "$cur"))
            ;;
    esac
}
complete -F _jaiv jaiv
