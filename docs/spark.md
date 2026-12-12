# Le Spark, deux projets

Le DGX Spark est une seule machine. Othman y fait tourner Megatron. AlwaysBot y tourne aussi, à côté, sans utiliser ses fichiers ni son compte.

## Séparation

- Deux comptes Linux. AlwaysBot n'entre pas dans le dossier de Megatron.
- Deux dossiers. Deux fichiers de clés. Rien n'est partagé.
- Un port pour AlwaysBot : 8787. Megatron garde le sien.
- Docker séparé, avec une limite de mémoire. AlwaysBot ne peut pas prendre toute la machine.
- Par défaut, AlwaysBot appelle MiniMax et DeepSeek. Il n'occupe pas le GPU.
- Un modèle local ne se lance que s'il reste assez de mémoire libre. Sinon la tâche attend, ou part sur un autre Spark plus tard.

## Ce qui ne peut pas être séparé

Les 128 Go sont une seule mémoire, CPU et GPU ensemble. Si Megatron et AlwaysBot chargent chacun un gros modèle en même temps, ils se gênent. La règle évite ce cas : un seul gros modèle à la fois, sauf s'il reste de la place.

## Le reste du projet

Ce qu'on installe sur le PC Windows doit avoir le même chemin sur le Spark. Le Spark est Ubuntu : on utilise `install.sh`, pas le script Windows. Le comportement du bot est le même.
