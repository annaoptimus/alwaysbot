# AlwaysBot sur Windows

Le bot est en Python. Il n'a pas besoin d'Ubuntu pour tourner. Seul `install.sh` était écrit pour Ubuntu, parce que les premières machines prévues l'étaient.

Sur le PC Windows, dans un dossier où le repo est cloné :

```powershell
git clone https://github.com/annaoptimus/alwaysbot.git
cd alwaysbot
powershell -ExecutionPolicy Bypass -File .\install-windows.ps1
$env:PYTHONPATH = "src"
py -3 -m alwaysbot serve
```

La page est sur http://127.0.0.1:8787

Les clés d'API vont dans `.env`, qui n'est pas envoyé sur GitHub. Docker, pour isoler plusieurs bots, reste une option plus tard. Il n'est pas nécessaire pour lancer celui-ci.
