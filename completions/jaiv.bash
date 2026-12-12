# bash completion for jaiv. Source it, or put it in a bash-completion directory.
# SPDX-License-Identifier: MIT
_jaiv() {
    local cur=${COMP_WORDS[COMP_CWORD]}
    local prev=${COMP_WORDS[COMP_CWORD-1]}
    local cmds="responder detener arbol doctor hook historial"
    local flags="-h --help --version -m --una -g -z -a -M -L --sin-uso --solo-lectura --json"
    local hflags="--desde --proyecto --proveedor --comparar --cuenta --dias --arbol --uso --indexar --reconstruir --borrar --antes --todo --json"
    COMPREPLY=()
    if [ "$COMP_CWORD" -eq 1 ]; then
        COMPREPLY=($(compgen -W "$cmds $flags" -- "$cur"))
        return 0
    fi
    case ${COMP_WORDS[1]} in
        arbol)
            [ "$prev" = -w ] || COMPREPLY=($(compgen -W "-w" -- "$cur"))
            ;;
        historial)
            case $prev in
                --comparar) COMPREPLY=($(compgen -W "modelo rol proveedor" -- "$cur")) ;;
                --desde | --proyecto | --proveedor | --cuenta | --dias | --arbol | --antes) ;;
                *) COMPREPLY=($(compgen -W "$hflags" -- "$cur")) ;;
            esac
            ;;
        responder | detener | doctor | hook) ;;
        *)
            [ "$prev" = -m ] || COMPREPLY=($(compgen -W "$flags" -- "$cur"))
            ;;
    esac
}
complete -F _jaiv jaiv
