#!/bin/bash

ESEK_PATH="$HOME/git_clones/esek"

# Free tab
gnome-terminal --tab --working-directory="$ESEK_PATH/ekorre" -- bash -c "
    export HISTFILE=\$(mktemp)
    history -c
    history -s 'cd $ESEK_PATH'
    history -w
    trap : INT
    cd $ESEK_PATH
    history -s 'cd $ESEK_PATH'
    history -w
    exec bash
"
# Docker tab
gnome-terminal --tab --working-directory="$ESEK_PATH/ekorre" -- bash -c "
    export HISTFILE=\$(mktemp)
    history -c
    history -s 'docker compose up -d && (cd $ESEK_PATH/auth && docker compose up -d) && docker ps'
    history -w
    trap : INT
    docker compose up -d && (cd $ESEK_PATH/auth && docker compose up -d) && docker ps
    history -s 'docker compose up -d && (cd $ESEK_PATH/auth && docker compose up -d) && docker ps'
    history -w
    exec bash
"

# Auth tab
gnome-terminal --tab --working-directory="$ESEK_PATH/auth" -- bash -c "
    export HISTFILE=\$(mktemp)
    history -c
    history -s 'yarn run dev'
    history -w
    trap : INT
    yarn run dev
    history -s 'yarn run dev'
    history -w
    exec bash
"

# Ekorre tab
gnome-terminal --tab --working-directory="$ESEK_PATH/ekorre" -- bash -c "
    export HISTFILE=\$(mktemp)
    history -c
    history -s 'npm run dev'
    history -w
    trap : INT
    npm run dev
    history -s 'npm run dev'
    history -w
    exec bash
"

# Efterphest tab
gnome-terminal --tab --working-directory="$ESEK_PATH/efterphest" -- bash -c "
    export HISTFILE=\$(mktemp)
    history -c
    history -s 'npm run dev'
    history -w
    trap : INT
    npm run dev
    history -s 'npm run dev'
    history -w
    exec bash
"