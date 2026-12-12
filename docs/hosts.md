# Les machines du projet

AlwaysBot est un seul projet. Il utilise les ordinateurs qui sont allumés et joignables, via Tailscale. Il ne les fond pas en une seule mémoire : il envoie le travail sur la machine qui a ce qu'il faut.

| Machine | Rôle | Sert à |
|---|---|---|
| Ce PC Windows | toujours allumé, léger | la page, les discussions, les tâches courantes |
| DGX Spark | calcul, réservé à Othman | les modèles locaux, le travail lourd |
| UGREEN | stockage | fichiers, sauvegardes, modèles entreposés |

## Règle

- Une tâche légère va sur le PC.
- Une tâche qui demande le GPU va sur le Spark, s'il est allumé.
- Un fichier lourd ou une sauvegarde va sur le UGREEN.
- On peut en ajouter d'autres. L'année prochaine, plusieurs DGX Spark travailleront en parallèle : une tâche lourde prend un Spark libre, une autre tâche lourde prend le suivant. Quand ils sont tous occupés ou éteints, la tâche attend.
- On voit qui est en ligne et qui est éteint.
- Une machine n'est utilisée que si son owner l'a autorisée.

## Statut

Le choix de la machine est codé. La connexion réelle à chaque ordinateur ne l'est pas encore.
