"""One named bot. It can call workspace tools before answering."""

from __future__ import annotations

import json
import time
import threading
from pathlib import Path

from alwaysbot.coffre import Coffre
from alwaysbot.config import load_config, route_targets
from alwaysbot.memory import Memory
from alwaysbot.provider import complete, model_label, start_meter, take_meter
from alwaysbot.browse import Web, model_text
from alwaysbot.linux_env import LinuxEnvs
from alwaysbot.tools import MAX_STEPS, TOOL_SPECS, describe_step, execute
from alwaysbot.tools import redact as hide_patterns
from alwaysbot.vault import Vault, Vaults, migrate_model_config

TOOL_GUIDE = """Tu peux coder dans ton propre dossier, comme un assistant de code. Outils, uniquement dans ton dossier :
- list_dir(path) : lister un dossier.
- read_file(path, start_line, end_line) : lire un fichier, avec les numéros de ligne.
- search_files(query, path, glob) : chercher un texte ou une expression régulière dans les fichiers.
- edit_file(path, old_text, new_text, replace_all) : modifier un fichier en remplaçant un texte exact. old_text doit apparaître une seule fois.
- write_file(path, content) : créer un fichier ou le remplacer en entier.
- run_command(command, timeout_s) : lancer une commande shell dans ton dossier (tests, scripts…). Le code de sortie est renvoyé.
- remember(text) : retenir un fait.
Pour coder : regarde d'abord les fichiers (list_dir, search_files, read_file), modifie avec edit_file plutôt que de réécrire tout le fichier, puis vérifie avec run_command (par exemple lancer les tests). Si un outil renvoie « error », corrige et réessaie. Ne sors jamais de ton dossier. Quand c'est fini, réponds brièvement : ce que tu as fait, les fichiers touchés, et le résultat des commandes.
Tu peux naviguer sur le web dans ton environnement. L'humain voit la page, l'adresse et chaque étape, et peut prendre la main.
- web_open(url) : ouvrir une page http ou https publique.
- web_follow(link) : suivre un lien de la page (numéro, ou adresse affichée).
- web_read() : relire la page ouverte.
- web_search(query) : chercher sur le web.
- web_fill(field, value) : remplir un champ (numéro ou nom) puis envoyer le formulaire.
Les adresses internes sont refusées. Ne mets pas de secret dans une adresse. Si l'humain a pris la main ou a arrêté, attends.
Utilise les outils quand il faut lire, modifier, lancer une commande, naviguer, ou retenir un fait. Sinon réponds directement."""

MAX_TOOL_ROUNDS = 24
OLD_TOOL_GUIDES_PREFIX = "Outils disponibles, uniquement dans ton dossier de travail"


class Reply(str):
    """The reply text, with the name of the model that wrote it (empty when unknown)."""

    model = ""
    usage = None
    steps: list = []

    def __new__(cls, text: str, model: str = ""):
        reply = super().__new__(cls, text)
        reply.model = model or ""
        reply.steps = []
        return reply


class Bot:
    def __init__(self, config_path: Path, home: Path, post=None):
        self.config = load_config(config_path)
        self.name = self.config.get("name") or "bot"
        self.home = Path(home)
        primary = Vault.for_home(self.home)
        # A second bot can use another folder but the same config. The keys stay with the config.
        config_home = Path(config_path).resolve().parent
        extras = []
        if config_home != self.home.resolve():
            extras.append(Vault.for_home(config_home))
        self.vault = Vaults(primary, extras)
        self.coffre = Coffre.for_home(self.home)
        migrate_model_config(self.config, Path(config_path), self.vault)
        self.memory = Memory(self.home / "bots" / self.name / "memory")
        self.workspace = self.home / "bots" / self.name / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)
        instructions = (self.config.get("instructions") or "").strip()
        system_path = self.memory.root / "system.md"
        if instructions and not system_path.read_text(encoding="utf-8").strip():
            self.memory.write_stable("system.md", self._seal(instructions))
        tools_path = self.memory.root / "tools.md"
        stored = tools_path.read_text(encoding="utf-8").strip()
        # The guide is also sent in the system prompt on every message (see _context), so older
        # installs learn the new tools even when tools.md was written by an earlier version.
        if not stored or stored.startswith(OLD_TOOL_GUIDES_PREFIX):
            self.memory.write_stable("tools.md", TOOL_GUIDE)
        self._post = post
        # Un Linux séparé par agent : each studio bot runs its commands in its own Linux, on Ubuntu.
        self.linux = LinuxEnvs(self.home)
        # Navigation web : the human sees the same session as the bot, in agents/<id>/web.
        self.web = Web(self.home)
        self._agent = threading.local()

    def _seal(self, text: str) -> str:
        """Mask vault secrets and confidential coffre names or bytes before they reach the model."""
        return self.coffre.redact(self.vault.redact(str("" if text is None else text)))

    def _seal_data(self, data):
        return self.coffre.redact_data(self.vault.redact_data(data))

    def _seal_history(self, history: list[dict] | None) -> list[dict] | None:
        if not history:
            return history
        sealed = []
        for turn in history:
            if isinstance(turn, dict):
                item = dict(turn)
                item["text"] = self._seal(str(turn.get("text") or turn.get("content") or ""))
                sealed.append(item)
            else:
                sealed.append(turn)
        return sealed

    def _seal_messages(self, messages: list[dict]) -> list[dict]:
        sealed = []
        for message in messages:
            if not isinstance(message, dict):
                sealed.append(message)
                continue
            item = dict(message)
            content = item.get("content")
            if isinstance(content, str):
                item["content"] = self._seal(content)
            calls = item.get("tool_calls")
            if isinstance(calls, list):
                sealed_calls = []
                for call in calls:
                    if not isinstance(call, dict):
                        sealed_calls.append(call)
                        continue
                    cloned = dict(call)
                    function = dict(cloned.get("function") or {})
                    arguments = function.get("arguments")
                    if isinstance(arguments, str):
                        function["arguments"] = self._seal(arguments)
                    cloned["function"] = function
                    sealed_calls.append(cloned)
                item["tool_calls"] = sealed_calls
            sealed.append(item)
        return sealed

    @staticmethod
    def _with_brief(messages: list[dict], brief: str) -> list[dict]:
        """Put the bot's own instructions in the system message, after the stable prefix."""
        brief = (brief or "").strip()
        if not brief:
            return messages
        if messages and messages[0].get("role") == "system":
            messages[0] = {"role": "system", "content": messages[0]["content"] + "\n\n" + brief}
        else:
            messages.insert(0, {"role": "system", "content": brief})
        return messages

    def _with_guide(self, messages: list[dict]) -> list[dict]:
        """Send the current tool guide every time, unless tools.md already carries it."""
        if messages and messages[0].get("role") == "system":
            if TOOL_GUIDE in messages[0]["content"]:
                return messages
            messages[0] = {"role": "system", "content": messages[0]["content"] + "\n\n" + TOOL_GUIDE}
        else:
            messages.insert(0, {"role": "system", "content": TOOL_GUIDE})
        return messages

    def _agent_memory(self, create: bool = False):
        """The studio bot's own graph, when this reply is for one agent that has a folder."""
        agent = str(getattr(self._agent, "id", "") or "")
        if not agent:
            return None
        try:
            folder = self.linux.agent_dir(agent)
        except (OSError, ValueError):
            return None
        graph = folder / "memory" / "graph.json"
        if not (folder / "environnement.txt").exists() and not graph.exists():
            return None
        if not create and not graph.exists():
            return None
        return Memory(folder / "memory")

    def _context(self, text: str, history: list[dict] | None) -> list[dict]:
        """The messages sent to the model. With a history, only that discussion's turns are used.

        Facts come from this agent's graph when it has one. They are added to the question,
        after the stable prefix, and a neighbor of a matching fact can be included.
        """
        agent_memory = self._agent_memory()
        sources = [agent_memory] if agent_memory is not None else None
        if history is None:
            messages = self.memory.messages(text, sources=sources)
        else:
            messages = self.memory.messages(text, turns=history, sources=sources)
        return self._with_guide(messages)

    def folder_of(self, agent_id: str) -> tuple[Path, bool]:
        """Where this reply's tools work, and whether commands run in the agent's separate Linux.

        A studio bot always works in its own folder, agents/<id>/linux: the folder its separate
        Linux mounts on /workspace, so the files are the same with or without the separate Linux.
        Without a studio bot (command line, older calls), the shared bots/<name>/workspace stays.
        """
        agent = str(agent_id or "")
        if not agent:
            return self.workspace, False
        try:
            folder = self.linux.linux_dir(agent)
            folder.mkdir(parents=True, exist_ok=True)
        except (OSError, ValueError):
            return self.workspace, False
        try:
            ok, _reason = self.linux.probe()
        except OSError:
            ok = False
        return folder, bool(ok)

    def _linux_agent(self) -> str:
        """The studio bot whose own Linux is used for this reply, or '' for the shared workspace."""
        agent = getattr(self._agent, "id", "")
        if not agent:
            return ""
        try:
            ok, _reason = self.linux.probe()
            if not ok:
                return ""
            self.linux.agent_dir(agent)
        except (OSError, ValueError):
            return ""
        return agent

    def _enter(self, agent_id: str) -> str:
        previous = getattr(self._agent, "id", "")
        self._agent.id = str(agent_id or "")
        return previous

    def chat(self, text: str, brief: str = "", history: list[dict] | None = None, agent_id: str = "") -> "Reply":
        previous = self._enter(agent_id)
        start_meter()
        try:
            reply = self._chat(text, brief, history)
        except BaseException:
            take_meter()
            raise
        finally:
            self._agent.id = previous
        reply.usage = take_meter()
        return reply

    def _chat(self, text: str, brief: str = "", history: list[dict] | None = None) -> "Reply":
        text = self._seal(text)
        brief = self._seal(brief)
        history = self._seal_history(history)
        messages = self._with_brief(self._context(text, history), brief)
        reply = ""
        used: dict | None = None
        steps: list[dict] = []
        agent_id = getattr(self._agent, "id", "")
        for round_index in range(MAX_TOOL_ROUNDS):
            kwargs = {"tools": TOOL_SPECS}
            if self._post is not None:
                kwargs["post"] = self._post
            if round_index == MAX_TOOL_ROUNDS - 1 and steps:
                # Last round: no more tools, the model sums up what it did.
                kwargs["tools"] = None
                messages.append({
                    "role": "user",
                    "content": "Limite d'outils atteinte. N'appelle plus d'outil : résume ce que tu as fait, "
                               "ce qui marche et ce qui reste à faire.",
                })
            message, used = complete(route_targets(self.config), self._seal_messages(messages), vault=self.vault, **kwargs)
            tool_calls = message.get("tool_calls") or []
            if not tool_calls or kwargs["tools"] is None:
                reply = self._seal(message.get("content") or "")
                if not reply and steps:
                    reply = "J'ai utilisé mes outils, voici ce que j'ai fait (voir les étapes)."
                break
            messages.append(message)
            for call in tool_calls:
                fn = call.get("function") or {}
                name = fn.get("name") or ""
                raw_args = fn.get("arguments") or "{}"
                if isinstance(raw_args, str):
                    try:
                        args = json.loads(raw_args or "{}")
                    except json.JSONDecodeError:
                        args = {}
                else:
                    args = raw_args
                if not isinstance(args, dict):
                    args = {}
                started = time.monotonic()
                result = self._run_tool(name, args, agent_id)
                shown = self._seal_data(args)
                if name == "web_fill" and isinstance(shown, dict):
                    shown = {key: value for key, value in shown.items() if key != "value"}
                steps.append(describe_step(name, shown, result, time.monotonic() - started))
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id") or name,
                        "content": result,
                    }
                )
        else:
            reply = reply or "trop d'outils, je m'arrête"
        if not reply and steps:
            reply = "Limite d'outils atteinte. Voici ce que j'ai fait (voir les étapes)."
        reply = Reply(reply, model_label(used))
        reply.steps = steps[:MAX_STEPS]
        if history is None:
            self.memory.add_turn("user", text)
            self.memory.add_turn("assistant", self._seal(str(reply)))
        return reply

    def _run_tool(self, name: str, args: dict, agent_id: str) -> str:
        """Run one tool in the bot's own folder. A tool error is returned to the model, never raised."""
        try:
            if str(name or "").startswith("web_"):
                return self._seal(hide_patterns(self._web_tool(name, args if isinstance(args, dict) else {}, agent_id)))
            folder, separate = self.folder_of(agent_id)
            runner = None
            if separate:
                # Commands stay inside the agent's own Linux: never the host shell in that case.
                self.linux.prepare(agent_id)
                runner = lambda command, timeout=None, agent=agent_id: (
                    self.linux.run(agent, command, timeout=timeout) if timeout else self.linux.run(agent, command)
                )
            remembered = self._agent_memory(create=True) if name == "remember" else None
            if name == "remember":
                call_args = dict(args) if isinstance(args, dict) else {}
                call_args["text"] = self._seal(str(call_args.get("text") or ""))
            else:
                call_args = args
            result = str(execute(name, call_args, folder, remembered or self.memory, runner=runner))
            return self._seal(hide_patterns(result))
        except Exception as exc:  # the reply goes on, the model sees what went wrong
            return self._seal("error: " + (str(exc) or exc.__class__.__name__))

    def _web_tool(self, name: str, args: dict, agent_id: str) -> str:
        """web_* runs in this agent's session. The human can see it and take the hand."""
        actions = {"web_open": "open", "web_follow": "follow", "web_read": "read", "web_search": "search", "web_fill": "fill"}
        if name not in actions:
            return "error: unknown tool " + name
        agent = str(agent_id or "").strip() or "bot"
        try:
            view = self.web.act(
                agent,
                actions[name],
                "bot",
                url=str(args.get("url") or ""),
                query=str(args.get("query") or ""),
                link=str(args.get("link") or ""),
                field=str(args.get("field") or ""),
                value=str(args.get("value") or ""),
            )
        except ValueError as exc:
            return "error: " + str(exc)
        return model_text(view)

    def reply_local(self, text: str, brief: str = "", history: list[dict] | None = None, agent_id: str = "") -> "Reply":
        """Answer without the online model, from memory on this device."""
        previous = self._enter(agent_id)
        try:
            return self._reply_local(text, brief, history)
        finally:
            self._agent.id = previous

    def _reply_local(self, text: str, brief: str = "", history: list[dict] | None = None) -> "Reply":
        text = self._seal(text)
        brief = self._seal(brief)
        history = self._seal_history(history)
        local = (self.config.get("routing") or {}).get("local")
        if isinstance(local, dict) and local.get("base_url") and local.get("model"):
            try:
                messages = self._seal_messages(self._with_brief(self._context(text, history), brief))
                kwargs = {}
                if self._post is not None:
                    kwargs["post"] = self._post
                message, _target = complete([local], messages, vault=self.vault, **kwargs)
                reply = self._seal(message.get("content") or "")
                if reply:
                    reply = Reply(reply, "Sur cet appareil")
                    if history is None:
                        self.memory.add_turn("user", text)
                        self.memory.add_turn("assistant", reply)
                    return reply
            except Exception:
                pass
        pool = self._agent_memory() or self.memory
        facts = pool.select(text, limit=3)
        if facts:
            lines = "\n".join("- " + node["text"] for node in facts)
            reply = "Réponse sur cet appareil, d'après la mémoire :\n" + lines
        else:
            reply = "Réponse sur cet appareil. J'ai noté : " + text
        reply = Reply(self._seal(reply))
        if history is None:
            self.memory.add_turn("user", text)
            self.memory.add_turn("assistant", reply)
        return reply

    def remember(self, text: str) -> str:
        return self.memory.add_node("fact", self._seal(text))
