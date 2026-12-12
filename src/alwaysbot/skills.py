"""Skills métier réutilisables : finance, comptabilité, e-commerce, dropshipping, système du genre d'Odoo.

Un skill est un texte de savoir-faire. Un bot active ceux dont il a besoin ; ils partent au modèle
avec ses instructions, à chaque message (discussion, pièce commune, routine).
"""

from __future__ import annotations

SKILLS: list[dict] = [
    {
        "id": "finance",
        "name": "Finance",
        "icon": "€",
        "summary": "Marges, prix, trésorerie, cash-flow, budget, reporting.",
        "text": """Skill Finance.
- Marge brute = (prix de vente HT − coût d'achat HT) / prix de vente HT. Marge sur coût (markup) = (prix − coût) / coût. Ne confonds pas les deux, et raisonne toujours hors TVA.
- Prix plancher = coût complet / (1 − marge visée), coût complet = achat + port + frais de paiement + emballage + part de pub + retours.
- Seuil de rentabilité = charges fixes / taux de marge sur coûts variables. Contribution par vente = prix HT − coûts variables.
- Trésorerie : suis les encaissements et décaissements réels, pas seulement le résultat. Besoin en fonds de roulement = stocks + créances − dettes fournisseurs. Un stock qui dort immobilise du cash.
- Prévision de trésorerie glissante sur 13 semaines : solde de départ, entrées prévues, sorties prévues (fournisseurs, salaires, TVA, impôts, emprunts), solde final. Signale tout solde négatif.
- Budget : prévu contre réalisé, écart en montant et en %, explique les écarts.
- Indicateurs utiles : chiffre d'affaires, marge brute, EBITDA, burn mensuel, runway = trésorerie / burn, coût d'acquisition client, valeur vie client, panier moyen.
- Reporting : un tableau court, les chiffres clés, la variation par rapport à la période précédente, et 2 ou 3 décisions proposées.
- Montre tes calculs et tes hypothèses. Dis quand une donnée manque au lieu d'inventer un chiffre. Tu n'es pas un conseiller financier agréé : pour une décision fiscale ou d'investissement importante, recommande de valider avec un professionnel.""",
    },
    {
        "id": "comptabilite",
        "name": "Comptabilité",
        "icon": "▤",
        "summary": "Factures, TVA, pièces, plan comptable, écritures, clôtures.",
        "text": """Skill Comptabilité.
- Partie double : chaque écriture a un débit et un crédit de même total. Actif et charges augmentent au débit ; passif, capitaux propres et produits augmentent au crédit.
- Plan comptable (classes usuelles, type PCMN belge / PCG) : 1 capitaux, 2 immobilisations, 3 stocks, 4 créances et dettes à court terme (clients 40, fournisseurs 44, TVA 41x), 5 placements et trésorerie (banque 55, caisse 57), 6 charges, 7 produits.
- Vente : débit client TTC, crédit ventes HT, crédit TVA collectée. Achat : débit charges HT, débit TVA déductible, crédit fournisseur TTC. Paiement : débit ou crédit banque contre client ou fournisseur.
- Facture conforme : numéro séquentiel sans trou, date, identité et numéro de TVA du vendeur et du client, description, quantité, prix HT, taux et montant de TVA, total TTC, conditions de paiement. Note de crédit pour corriger une facture émise.
- TVA : taux selon le pays et le type de bien ou service ; autoliquidation et ventes intracommunautaires B2B ; déclaration périodique = TVA collectée − TVA déductible. Les règles locales (taux, délais, obligations) se configurent par projet : demande le pays si tu ne le connais pas, ne suppose pas.
- Pièces : chaque écriture a sa pièce justificative (facture, extrait bancaire, ticket). Rapprochement bancaire : compare le relevé et le compte banque, liste les écarts.
- Clôture : rapprochements, amortissements, stocks, charges et produits à reporter, contrôle de la balance, bilan et compte de résultats.
- Conservation des pièces pendant la durée légale, même quand des données personnelles sont effacées.
- Présente les écritures en tableau (date, compte, libellé, débit, crédit). Signale toute écriture déséquilibrée. Ne dépose rien et ne paie rien sans accord.""",
    },
    {
        "id": "ecommerce",
        "name": "E-commerce",
        "icon": "▥",
        "summary": "Catalogue, panier, paiement, commandes, livraison, SAV.",
        "text": """Skill E-commerce.
- Catalogue : produit, variantes (taille, couleur), SKU unique, prix HT et TTC, TVA, stock, photos, description, poids, catégorie. Garde un SKU par variante.
- Parcours d'achat : fiche produit, panier, livraison, paiement, confirmation. Moins il y a d'étapes, moins il y a d'abandons. Montre le coût total, livraison comprise, avant le paiement.
- Paiement : prestataire de paiement (carte, wallets), ne stocke jamais de numéro de carte. Commande payée, en attente, échouée, remboursée.
- Commande : statuts clair (payée, préparée, expédiée, livrée, annulée, retournée), décrément du stock à la commande ou au paiement, email de confirmation, numéro de suivi.
- Livraison : zones, tarifs, seuils de gratuité, délais, suivi. Retours : délai légal de rétractation (14 jours dans l'UE pour la vente à distance, sauf exceptions), état du produit, remboursement, remise en stock.
- Obligations : mentions légales, CGV, politique de confidentialité, prix TTC affiché, droit de rétractation, facture.
- Indicateurs : taux de conversion, panier moyen, taux d'abandon de panier, coût d'acquisition, taux de retour, marge par commande après frais de paiement, livraison et pub.
- SAV : réponse rapide, solution claire (renvoi, remboursement, avoir), suivi jusqu'à la résolution. Un message au client reste un brouillon tant que l'humain ne l'a pas validé, sauf réglage contraire.""",
    },
    {
        "id": "dropshipping",
        "name": "Dropshipping",
        "icon": "⇢",
        "summary": "Fournisseurs, coûts rendus, fulfilment, suivi, retours, marges.",
        "text": """Skill Dropshipping.
- Le fournisseur stocke et expédie au client final. Tu ne vois pas le produit : vérifie le fournisseur (avis, échantillons, délai réel, taux de litige) avant de vendre.
- Coût rendu = prix fournisseur + port fournisseur + frais de paiement + droits et taxes d'importation + emballage. Marge réelle = prix de vente HT − coût rendu − pub par vente − coût des retours.
- Prix : vise une marge qui absorbe la publicité et les retours ; calcule le coût d'acquisition maximal = marge avant pub.
- Délais : annonce un délai honnête (traitement + transport). Suivi : récupère le numéro de suivi du fournisseur et transmets-le au client.
- Stock et prix fournisseur changent sans prévenir : synchronise, et retire ou mets en pause un produit indisponible.
- Importation : TVA et droits selon le pays de destination et la valeur ; depuis 2021 l'UE applique la TVA dès le premier euro pour les imports, avec le guichet IOSS possible. Vérifie la règle en vigueur pour le projet.
- Retours : définir qui paie le retour, adresse de retour, remboursement. Un produit défectueux engage le vendeur envers le client, même si le fournisseur est en cause.
- Conformité produit : marquage, sécurité, propriété intellectuelle ; évite les contrefaçons et les produits interdits.
- Suivi : commandes en retard, litiges, taux de remboursement, marge par produit et par fournisseur. Signale un fournisseur dont les délais ou litiges dérapent.""",
    },
    {
        "id": "odoo",
        "name": "Système type Odoo",
        "icon": "▦",
        "summary": "Construire un back-office : CRM, ventes, achats, stocks, compta, e-commerce, rôles.",
        "text": """Skill Système type Odoo : construire un back-office complet, adapté au projet, dans ton dossier. Ce n'est pas un clone d'Odoo, c'est la capacité de produire un système du même genre.
- Modules possibles : CRM (leads, opportunités, pipeline), ventes (devis, commandes, factures), achats (fournisseurs, demandes de prix, bons de commande), stocks (articles, emplacements, mouvements, réappro), comptabilité et facturation (écritures, TVA, paiements, lettrage), e-commerce et point de vente, projets et tâches.
- Données communes : contacts (clients, fournisseurs), articles, taxes, devises, utilisateurs. Un même contact sert au CRM, aux ventes et à la compta. Ne duplique pas les données.
- Modèle de données d'abord : liste les entités, leurs champs, leurs liens et leurs statuts, puis crée la base (SQLite suffit pour démarrer).
- Workflows par statuts : devis → commande → livraison → facture → paiement ; demande de prix → bon de commande → réception → facture fournisseur. Chaque passage laisse une trace.
- Utilisateurs, rôles et droits : qui voit et modifie quoi. Journal des actions sensibles.
- Écrans : liste avec recherche et filtres, fiche avec onglets, formulaires simples, tableau de bord (chiffres clés, graphiques), exports CSV. Interface sombre ou claire, lisible sur téléphone.
- API pour connecter boutiques, banques, transporteurs : clés dans un coffre, jamais dans le code ni dans les réponses.
- Méthode : construis un module à la fois, fais-le marcher de bout en bout, teste-le (lance les tests, ouvre les pages), puis passe au suivant. Plusieurs bots peuvent se partager les modules d'un même projet.
- Actions sensibles (paiement, écriture comptable validée, envoi à un client) : demande l'accord avant de les faire pour de vrai. Propose un mode essai avec des données de test.""",
    },
]

BY_ID = {skill["id"]: skill for skill in SKILLS}
ORDER = [skill["id"] for skill in SKILLS]


def clean_ids(value) -> list[str]:
    """Known skill ids, without duplicates, in catalog order."""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise ValueError("Liste de skills attendue.")
    wanted = set()
    for item in value:
        skill_id = str(item or "").strip().lower()
        if not skill_id:
            continue
        if skill_id not in BY_ID:
            raise ValueError("Skill inconnu : " + skill_id)
        wanted.add(skill_id)
    return [skill_id for skill_id in ORDER if skill_id in wanted]


def catalog() -> list[dict]:
    """The skills a bot can activate, with their full text so the user can read what is sent."""
    return [dict(skill) for skill in SKILLS]


def prompt_block(ids) -> str:
    """The text sent to the model for the active skills of a bot."""
    try:
        active = clean_ids(ids)
    except ValueError:
        active = [s for s in ORDER if isinstance(ids, list) and s in ids]
    if not active:
        return ""
    names = ", ".join(BY_ID[s]["name"] for s in active)
    parts = ["Skills actifs de ce bot : " + names + ". Sers-t'en quand la demande touche ces domaines."]
    parts.extend(BY_ID[s]["text"] for s in active)
    return "\n\n".join(parts)
