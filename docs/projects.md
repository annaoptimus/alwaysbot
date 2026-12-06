# Suivi visuel des projets

Chaque projet a une vue d'avancement. On voit ce qui est fait, ce qui reste, et où ça bloque.

Les tâches sont les mêmes partout. Kanban, Gantt, carte mentale et matrice sont des vues, pas des listes séparées. Déplacer une carte met à jour les autres vues.

Le tableau du projet est partagé entre les membres. Chacun garde sa conversation privée avec le bot.

## Avancement et charge

- Par projet : fait, en cours, reste à faire, bloqué
- Par personne et par bot : nombre de tâches en cours et de celles qui arrivent à échéance
- Surcharge visible quand quelqu'un, ou un bot, a trop de choses en même temps
- Un goulot apparaît quand une colonne ou une personne concentre le travail

## Kanban

Colonnes selon l'état. Par défaut : À faire, En cours, Terminé. On peut en ajouter (En attente, Bloqué, À relire).

Une carte a un titre, un responsable (humain ou bot), une échéance, et un lien vers la discussion. Limite possible par colonne pour ne pas tout mettre en cours.

## Gantt

Les tâches sont posées dans le temps, avec dates de début et de fin, jalons, et dépendances (celle-ci attend celle-là). On voit le chemin qui retarde le reste. Même rôle qu'un Microsoft Project, en plus simple.

## Carte mentale

Autour d'un sujet central, des branches et des sous-tâches. Utile au démarrage et en brainstorming. Une branche peut devenir une tâche du Kanban.

## Matrice d'Eisenhower

Deux axes : urgent et important.

- Urgent et important : faire maintenant
- Important, pas urgent : planifier
- Urgent, pas important : déléguer (personne ou bot)
- Ni urgent ni important : abandonner ou sortir du projet

La matrice personnelle peut rester privée. Celle du projet est partagée.

## Tableau blanc

Zone libre, à plusieurs, sur place ou à distance : post-it, schémas, texte. Un post-it peut devenir une tâche. Le blanc n'est pas le Kanban.

## Pomodoro

Un minuteur sur une tâche. 25 minutes de travail, 5 de pause, réglable. Il ne notifie que la personne qui l'a lancé. Le bot peut le proposer, pas le démarrer tout seul.

## Lien avec le reste

- Les marqueurs de la liste (en cours, bloqué, terminé) reflètent l'état du projet, pas une deuxième liste
- Assigner une carte à quelqu'un crée un signal « action requise » pour cette personne, pas seulement un non-lu
- Quand le bot finit le travail lié à une carte, il la déplace lui-même (par exemple En cours vers Terminé)
- Deux personnes déplacent la même carte : celui qui bouge en second est prévenu que quelqu'un l'a déjà déplacée, et vers où. Rien ne change tant qu'il n'a pas validé. S'il valide, les autres sont avertis du nouveau déplacement. S'il annule, la carte reste où elle était. Le mouvement validé reste dans l'audit
- Le fuseau horaire de la personne s'applique aux échéances affichées

## Statut

Spécifié. Pas encore codé. Vient après le partage et la liste.
