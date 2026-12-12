# Cahier AlwaysBot

Grokcraft lit ce fichier en entier avant chaque ligne. Toutes les 5 minutes, si la ligne précédente est terminée, il code la première ligne `- [ ]`. Une seule. Il teste, il coche, il pousse sur main. Le PC peut être éteint. Au double-clic sur AlwaysBot, le PC récupère le commit après une sauvegarde dans `AlwaysBot-backups`.

## Ce qui a été décidé

AlwaysBot est le produit. Domaine : alwaysbot.ai. Les autres noms achetés ne sont pas le produit. C'est une alternative à Grok Bot, vendable comme Mausbot : des bots permanents, avec leur propre environnement, joignables de partout quand leur ordinateur est allumé.

Les machines du projet : le PC Windows déjà en route, le Spark 128 Go réservé d'abord à Othman, le UGREEN, Anna Raspberry, puis d'autres PC et des Spark en parallèle. AlwaysBot les utilise tous. Si un est éteint, le service continue ailleurs et note pourquoi. S'ils sont tous sains, le travail se répartit. Sur le Spark, AlwaysBot et Megatron ne se mélangent pas : compte, dossier, port et mémoire séparés. Tant que Megatron occupe le GPU, AlwaysBot passe par les API.

Les modèles se branchent comme sur Hermes : MiniMax d'abord parce que l'abonnement est là, puis DeepSeek, et les autres qu'on ajoutera, Qwen, Xiaomi, Z.ai, Claude, GPT. Plusieurs modèles par bot, avec une stratégie. Le préfixe stable reste en cache pour payer moins de tokens. La mémoire s'organise, et on doit pouvoir la voir.

L'écran ressemble à Grok, pas à une page de réglages. Liste à gauche, discussion au centre, lisible sur le téléphone. Bots avec icônes, projets, discussions, épingler, monter, non-lu, clic droit. Pas de Kanban sur l'accueil. On ajoute les fonctions une par une, et chacune doit marcher. Le design doit dépasser Grok et Mausbot en finition : typographie soignée, contrastes propres, espacements équilibrés, menus nets, transitions discrètes, bureau et téléphone irréprochables.

Plusieurs messages envoyés avant la réponse sont gardés et traités ensemble, comme Grok le fait mieux qu'OpenClaw. Hors ligne, en avion : demander avant d'envoyer, répondre seulement sur l'appareil, ou répondre ici puis améliorer au retour et dire ce qui a changé.

La connexion du produit : sur ce PC, la session s'ouvre seule. Sur le téléphone, par Tailscale. Plus tard, en public, alwaysbot.ai en HTTPS et un code reçu par email, pas un mot de passe stocké. Gmail se branche par la fenêtre Google, compte huuchihoang@gmail.com, jamais par un mot de passe d'application. GitHub par un jeton. Agenda, Drive et Slack suivent.

Un projet se partage. On invite, on peut rejeter, sauf l'admin. Chacun a sa conversation. Le bot connaît le projet en entier, comme Megatron. Othman, via Buzz (https://github.com/block/buzz) : les humains et les agents sont dans la même pièce, on mentionne un agent, il répond dans le fil, tout le monde voit le même travail.

Les bots se diagnostiquent tout seuls, et entre eux, sans attendre qu'on voie le bug. On suit le coût par bot, avec un avertissement avant le plafond. Pause d'urgence. Brouillon ou envoi direct. Routines. Notifications sur le téléphone et le PC. Recherche. Fichiers du projet, et plus tard les factures, commandes, réservations. Modèles de bots, héritage avec ou sans données privées. Effacement des données. Depuis n'importe quel ordinateur, on atteint les machines allumées.

Chaque agent a son dossier. Le Linux séparé est prévu sur le Spark, sans toucher à Megatron. Les bots doivent pouvoir coder comme Claude Code, et connaître la finance, l'e-commerce, le dropshipping, la comptabilité, au point de construire un système du genre d'Odoo. Ça s'ajoute par des instructions et des skills.

Rien de ce qui a été demandé n'est facultatif. La section À faire est la liste exhaustive. Grokcraft la prend dans l'ordre, une ligne à la fois. Il n'y a plus de section à ignorer.

La ville visuelle reprend l'idée de Simville et de Villesims, pas leur aspect. Villesims n'est ni assez beau, ni assez clair, ni assez intuitif. La version AlwaysBot doit être nettement plus belle et se comprendre sans mode d'emploi. Elle grandit ensuite. Elle ne remplace pas l'écran des discussions.

## Déjà en place

Discussions, bots, icônes, projets, épingler, monter, mémoire courte, clic droit, non-lu, dossier par agent, connecteur GitHub, Gmail par la fenêtre Google, session sur ce PC, raccourci AlwaysBot, sauvegarde avant mise à jour.

## À faire

- [x] Recherche dans le texte des discussions, pas seulement les noms.
- [x] Renommer un bot, un projet, une discussion, depuis le clic droit.
- [x] Cacher un bot, et le remettre.
- [x] Fichiers d'un projet, visibles dans la bibliothèque.
- [x] Les instructions du bot partent vraiment au modèle.
- [x] Plusieurs discussions par bot, sans écraser la précédente.
- [x] Plusieurs messages envoyés avant la réponse sont traités ensemble.
- [x] Afficher le modèle utilisé, MiniMax puis DeepSeek.
- [x] Agenda, Drive, puis Slack, sur le même modèle que Gmail.
- [x] Inviter quelqu'un sur un projet : conversation privée, mémoire du projet commune.
- [x] Un projet où les humains et les agents sont dans la même pièce, comme Buzz : on mentionne un agent, il répond dans le fil, tout le monde voit le travail.
- [x] Notification quand une réponse arrive et que la page n'est pas ouverte.
- [x] Avertissement quand un bot dépense trop.
- [x] Pause d'urgence du bot.
- [x] Les machines se déclarent, et une machine éteinte ne bloque pas les autres.
- [x] Un Linux séparé par agent sur le Spark, sans toucher à Megatron.
- [x] Dans la pièce commune, la réponse d'un agent qui mentionne un autre agent le fait répondre à son tour, dans le même fil.
- [x] L'invitation d'une personne ouvre vraiment son accès, pas seulement un nom noté sur le projet.
- [x] Étoile, marqueurs de projet, et une activité remonte la discussion sans passer devant les épinglées.
- [x] Brouillon avant envoi, ou envoi direct, au choix.
- [x] Hors ligne : demander avant d'envoyer, répondre seulement ici, ou répondre ici puis améliorer au retour en disant ce qui a changé.
- [x] Rôles Owner, Manager, Collaborator. Le manager invite. Personne ne rejette l'owner.
- [x] Routines : heure, jour, et déclencheur. Historique de chaque passage.
- [x] Le bot code dans son dossier : lire, modifier, lancer une commande, comme Claude Code.
- [x] Skills : finance, comptabilité, e-commerce, dropshipping, et construction d'un système du genre d'Odoo.
- [x] Mémoire en graphe, qu'on peut voir.
- [x] Diagnostic automatique : un bot en panne est signalé, un autre peut le relancer.
- [x] Vault : les secrets ne vont ni dans le prompt, ni dans une sauvegarde en clair.
- [x] Sauvegarde régulière, et restauration.
- [x] Coffre de photos et fichiers confidentiels : chiffrés dans le coffre, visibles seulement par le propriétaire, jamais en clair dans les sauvegardes ni envoyés au modèle par erreur.
- [x] Refonte du design et de l'ergonomie : dépasser Grok et Mausbot en finition visuelle, typographie, espacements, contrastes, animations discrètes, barre latérale, menus et saisie, tout en restant simple, sombre et irréprochable sur téléphone.
- [x] Journal : invitations, dépenses, envois.
- [x] Effacer les données d'une personne, en gardant la comptabilité le temps légal.
- [x] Le bot navigue sur le web dans son environnement, et l'humain peut voir et intervenir.
- [x] Connecter un compte pour récupérer factures, commandes ou réservations.
- [ ] Modèle de bot : on le copie avec ou sans ses données privées.
- [ ] Maison : piloter des appareils, dans l'esprit de Home Assistant.
- [ ] Voix : parler à un bot, et à plusieurs en même temps.
- [ ] Caméra en direct : le bot voit, commente, peut servir d'interprète ou d'aide sur place.
- [ ] Email propre à un bot. Numéro de téléphone en option, payant.
- [ ] Paiement : à l'usage ou au mois, pour que le projet tienne. Location d'un agent.
- [ ] Ville visuelle, première version : une carte claire, peu de boutons, plus belle et plus intuitive que Villesims. On comprend quoi faire sans explication.
- [ ] Ville visuelle, ensuite : l'agrandir par étapes, sans revenir à l'aspect de Villesims.
- [ ] Robots : un bot pourra plus tard habiter un corps. On prépare l'interface, on ne branche pas de machine.

## Références à ne pas recopier telles quelles

Villesims et Simville donnent l'idée d'une ville. Leur écran actuel n'est pas le modèle : pas assez beau, pas assez intuitif. Grok, ChatGPT, Claude, Mausbot, Hermes et Buzz (https://github.com/block/buzz) donnent les fonctions. L'écran des discussions reste celui de Grok.
