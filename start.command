#!/bin/bash
# Double-click this file to start the Survey Showdown.
# It opens a Terminal window showing the TV and phone-join URLs.
# Press Ctrl+C in that window to stop the game.
cd "$(dirname "$0")" || exit 1
echo "Starting the Survey Showdown..."
echo "(If macOS asks whether Python may accept incoming network"
echo " connections, click Allow so phones can join.)"
echo
python3 server.py
echo
echo "Game stopped. You can close this window."
read -r -p "Press Return to close..."
