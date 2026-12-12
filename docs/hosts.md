# Les machines du projet

AlwaysBot est un seul projet. Il utilise les ordinateurs qui sont allumés et joignables, via Tailscale. Il ne les fond pas en une seule mémoire : il envoie le travail sur la machine qui a ce qu'il faut.

| Machine | Rôle | Sert à |
|---|---|---|
| Ce PC Windows | léger | la page, les discussions, les tâches courantes |
| DGX Spark, puis plusieurs | calcul, le premier est pour Othman | les modèles locaux, le travail lourd |
| UGREEN | stockage | fichiers, sauvegardes, modèles entreposés |
| Anna Raspberry | toujours allumé | surveillance, SMS, tâches légères |

## Règle

Les machines se vérifient entre elles.

- Si tout le monde va bien, le travail est réparti. Plus il y a de machines saines, plus le système est puissant. Les Spark travaillent en parallèle.
- Si une machine tombe, les autres prennent ce qu'elles peuvent faire. Le service continue.
- En même temps, elles notent pourquoi : pas de réponse, SSH refusé, disque plein. On diagnostique la machine tombée, y compris Anna Raspberry, sans attendre que quelqu'un s'en aperçoive.
- Si plus aucune machine ne peut faire ce travail, la tâche attend. Un modèle local n'est pas lancé sur une machine sans GPU.
- Une machine n'entre dans le projet que si son owner l'a autorisée. On peut en ajouter d'autres.

## Statut

Le choix de la machine est codé. La connexion réelle à chaque ordinateur ne l'est pas encore.
