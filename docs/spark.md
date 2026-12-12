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

## Un Linux séparé par agent

Sur Ubuntu et le Spark, chaque agent a son propre Linux, dans `agents/<id>/linux` sous le dossier d'AlwaysBot. Ses commandes et ses fichiers y tournent, monté sur `/workspace`, avec le nom de machine `alwaysbot-<id>`.

- Il ne voit ni le dossier des autres agents, ni celui de Megatron, ni les clés d'AlwaysBot. Le système est en lecture seule.
- Pas de réseau, donc il ne joint pas le port de Megatron. Pas de GPU. 2 Go de mémoire au plus par commande, 20 secondes au plus.
- Rien n'est lancé hors du dossier d'AlwaysBot : aucun conteneur, compte ou port de Megatron n'est touché.
- Clic droit sur un bot, « Dossier de l'agent » : l'état de son Linux, « Préparer son Linux », « Vérifier ».
- Il faut `bubblewrap` (`sudo apt install bubblewrap` ; l'image Docker l'installe). Si la machine ne permet pas d'isoler, la fenêtre le dit, et les commandes ne repartent pas sur la machine elle-même.
- Sur Windows, rien ne change : le Linux séparé vient sur Ubuntu.
