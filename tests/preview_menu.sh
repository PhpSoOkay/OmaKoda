#!/usr/bin/env bash
# Превью меню чата: переименование + удаление.
set -uo pipefail
cd "$HOME/.config/omalauncher/widgets" || exit 1
CID=$(koda-owl list | jq -r '.[0].id')
owl-send koda-chat.owl set open ""
owl-send koda-chat.owl set menu "$CID"
owl-send koda-chat.owl set renameId "$CID"
owl-send koda-chat.owl set renameDraft "Новое имя чата"
owl-check koda-chat.owl >/dev/null 2>&1 && echo "превью меню готово: $CID"
