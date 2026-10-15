"""Bounded, resumable discovery from official observations, without market scores."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import uuid
from pathlib import Path

from filelock import FileLock, Timeout

from .niche_research import NicheResearch
from .publisher import PublicationBlocked


VERSION = 1
# Documented Data API quota units; these are not monetary charges or an account's quota.
QUOTA_UNITS = {"search": 100, "videos": 1}
QUOTA_SOURCE = "https://developers.google.com/youtube/v3/determine_quota_cost"
STOP_WORDS = set("the and with from this that your have for how what why new official video shorts full episode live music trailer как что это для или без про все этот новый видео смотреть выпуск официальный канал".split())


def stamp():
    return datetime.now(timezone.utc).isoformat()


def topic_hypotheses(items, used=()):
    """Transparent lexical hypotheses; not inferred audience, faceless or success."""
    seen = set(used)
    hypotheses = []
    for item in items:
        words = [word for word in re.findall(r"[^\W\d_]{3,}", item["title"].casefold()) if word not in STOP_WORDS]
        query = " ".join(dict.fromkeys(words))[:80].strip()
        if not query or query in seen:
            continue
        seen.add(query)
        hypotheses.append({"query": query, "source_video_ids": [item["video_id"]],
                           "method": "title_terms_v1", "confidence": "lexical_hypothesis"})
    return hypotheses


class DiscoveryBudget:
    def __init__(self, discovery, run_id):
        self.discovery = discovery
        self.run_id = run_id
        self.last_observed_at = None

    @staticmethod
    def key(resource, parameters):
        return hashlib.sha256(json.dumps([resource, parameters], sort_keys=True).encode()).hexdigest()

    def branch_units(self, query, options):
        search = {"part": "snippet", "type": "video", "q": query, "regionCode": options["region"],
                  "relevanceLanguage": options["language"], "maxResults": options["max_results"], "order": "relevance"}
        with self.discovery.service.db() as db:
            row = db.execute("SELECT * FROM niche_discovery_requests WHERE run_id=? AND key=?", (self.run_id, self.key("search", search))).fetchone()
            if not row:
                return 101
            if row["state"] != "completed":
                return 0  # The request path will stop on the persisted unknown outcome.
            ids = [item.get("id", {}).get("videoId") for item in json.loads(row["response"]) if isinstance(item.get("id"), dict)]
            ids = list(dict.fromkeys(ident for ident in ids if isinstance(ident, str) and re.fullmatch("[A-Za-z0-9_-]{11}", ident)))
            if not ids:
                return 0
            detail = {"part": "snippet,contentDetails,statistics", "id": ",".join(ids), "maxResults": options["max_results"]}
            return 0 if db.execute("SELECT 1 FROM niche_discovery_requests WHERE run_id=? AND key=?", (self.run_id, self.key("videos", detail))).fetchone() else 1

    def request(self, resource, parameters, fetch):
        service = self.discovery.service
        key = self.key(resource, parameters)
        with service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            run = db.execute("SELECT * FROM niche_discovery_runs WHERE id=?", (self.run_id,)).fetchone()
            row = db.execute("SELECT * FROM niche_discovery_requests WHERE run_id=? AND key=?", (self.run_id, key)).fetchone()
            if row:
                if row["state"] == "completed":
                    self.last_observed_at = row["started"]
                    return json.loads(row["response"])
                raise PublicationBlocked("Исход предыдущего запроса исследования неизвестен; сохранённая квота не освобождена")
            if run["cancelled"]:
                raise PublicationBlocked("Исследование отменено; новые запросы не отправлены")
            options = json.loads(run["options"])
            units = QUOTA_UNITS[resource]
            if run["reserved_units"] + units > options["max_quota_units"]:
                raise PublicationBlocked("Достигнут явный предел квоты исследования; расширение поиска остановлено")
            self.last_observed_at = stamp()
            db.execute("INSERT INTO niche_discovery_requests VALUES(?,?,?,?,?,?,?,?)",
                       (self.run_id, key, resource, json.dumps(parameters), units, "unknown", None, self.last_observed_at))
            db.execute("UPDATE niche_discovery_runs SET reserved_units=reserved_units+? WHERE id=?", (units, self.run_id))
        # Reserve before HTTP; unknown outcomes cannot be replayed by a retry.
        items = fetch()
        with service.db() as db:
            db.execute("UPDATE niche_discovery_requests SET state='completed',response=? WHERE run_id=? AND key=?",
                       (json.dumps(items, ensure_ascii=False), self.run_id, key))
        return items


class NicheDiscovery:
    def __init__(self, service):
        self.service = service
        self.research = NicheResearch(service)
        with service.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS niche_discovery_runs(
                id TEXT PRIMARY KEY,channel TEXT NOT NULL,options TEXT NOT NULL,
                status TEXT NOT NULL,cancelled INTEGER NOT NULL DEFAULT 0,
                reserved_units INTEGER NOT NULL DEFAULT 0,report TEXT,created TEXT NOT NULL,expires TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS niche_discovery_requests(
                run_id TEXT NOT NULL,key TEXT NOT NULL,resource TEXT NOT NULL,parameters TEXT NOT NULL,
                units INTEGER NOT NULL,state TEXT NOT NULL,response TEXT,started TEXT NOT NULL,
                PRIMARY KEY(run_id,key));
            CREATE TABLE IF NOT EXISTS niche_discovery_tombstones(
                id TEXT PRIMARY KEY,channel TEXT NOT NULL,expired_at TEXT NOT NULL);
            """)
            self._purge_expired(db)

    @staticmethod
    def _purge_expired(db):
        now = stamp()
        expired = list(db.execute("SELECT id,channel FROM niche_discovery_runs WHERE expires<?", (now,)))
        for ident, channel in expired:
            # Keep only our opaque request identity, never API observations.
            db.execute("INSERT OR IGNORE INTO niche_discovery_tombstones VALUES(?,?,?)", (ident, channel, now))
            db.execute("DELETE FROM niche_discovery_requests WHERE run_id=?", (ident,))
            db.execute("DELETE FROM niche_discovery_runs WHERE id=?", (ident,))
            db.execute("DELETE FROM niche_research WHERE id=?", (ident,))

    def latest(self, channel_id):
        self.service.channel_config(channel_id)
        with self.service.db() as db:
            self._purge_expired(db)
            row = db.execute("SELECT * FROM niche_discovery_runs WHERE channel=? ORDER BY created DESC LIMIT 1", (channel_id,)).fetchone()
        return self._public(row) if row else None

    def _public(self, row):
        return {"id": row["id"], "channel_id": row["channel"], "options": json.loads(row["options"]),
                "status": row["status"], "cancelled": bool(row["cancelled"]), "reserved_quota_units": row["reserved_units"],
                "created_at": row["created"], "expires_at": row["expires"],
                "report": json.loads(row["report"]) if row["report"] else None}

    def cancel(self, channel_id, run_id):
        self.service.channel_config(channel_id)
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM niche_discovery_runs WHERE id=? AND channel=?", (run_id, channel_id)).fetchone()
            if not row:
                raise ValueError("Исследование этого канала не найдено")
            db.execute("UPDATE niche_discovery_runs SET cancelled=1 WHERE id=?", (run_id,))
            if row["report"]:
                report = json.loads(row["report"])
                report.update(status="cancelled", selection_ready=False)
                encoded = json.dumps(report, ensure_ascii=False)
                db.execute("UPDATE niche_discovery_runs SET status='cancelled',report=? WHERE id=?", (encoded, run_id))
                db.execute("UPDATE niche_research SET report=? WHERE id=? AND channel=?", (encoded, run_id, channel_id))
        return {"id": run_id, "cancelled": True}

    def run(self, channel_id, *, request_id, region="US", language="en", max_queries=2, max_results=12, max_quota_units=203):
        try:
            run_id = str(uuid.UUID(request_id))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("Нужен стабильный UUID исследования для безопасного повтора") from None
        if type(max_queries) is not int or not 1 <= max_queries <= 4:
            raise ValueError("Выберите 1–4 поисковые гипотезы")
        if type(max_quota_units) is not int or not 102 <= max_quota_units <= 405:
            raise ValueError("Предел исследования: 102–405 единиц квоты YouTube")
        if type(max_results) is not int or not 1 <= max_results <= 25:
            raise ValueError("Выберите 1–25 результатов в запросе")
        if not isinstance(region, str) or not re.fullmatch("[A-Z]{2}", region):
            raise ValueError("Нужен двухбуквенный регион YouTube")
        if not isinstance(language, str) or not re.fullmatch("[a-z]{2,3}", language):
            raise ValueError("Нужен код языка из 2–3 букв")
        self.service.channel_config(channel_id)
        options = {"version": VERSION, "region": region, "language": language, "max_queries": max_queries,
                   "max_results": max_results, "max_quota_units": max_quota_units}
        directory = Path(self.service.data_dir) / "autotube" / "discovery-locks"
        directory.mkdir(parents=True, exist_ok=True)
        lock = FileLock(str(directory / (channel_id + ".lock")))
        try:
            lock.acquire(timeout=0)
        except Timeout:
            raise PublicationBlocked("Исследование этого канала уже выполняется") from None
        try:
            with self.service.db() as db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM niche_discovery_tombstones WHERE id=?", (run_id,)).fetchone():
                    raise ValueError("Наблюдения этого UUID истекли; повтор не создаёт новое исследование")
                row = db.execute("SELECT * FROM niche_discovery_runs WHERE id=?", (run_id,)).fetchone()
                if row:
                    if row["channel"] != channel_id or json.loads(row["options"]) != options:
                        raise ValueError("UUID уже связан с другим каналом или параметрами исследования")
                    if row["expires"] < stamp():
                        raise ValueError("Наблюдения истекли; начните новое явно ограниченное исследование")
                    if row["status"] != "running":
                        return self._public(row)
                else:
                    now = datetime.now(timezone.utc)
                    db.execute("INSERT INTO niche_discovery_runs(id,channel,options,status,created,expires) VALUES(?,?,?,'running',?,?)",
                               (run_id, channel_id, json.dumps(options), now.isoformat(), (now + timedelta(days=7)).isoformat()))
            return self._execute(channel_id, run_id, options)
        finally:
            lock.release()

    def _execute(self, channel_id, run_id, options):
        budget = DiscoveryBudget(self, run_id)
        items, branches, cards = {}, [], []
        diagnostic = None
        status = "completed"
        def collect(query):
            return self.research.collect(channel_id, query=query, region=options["region"], language=options["language"],
                                         max_results=options["max_results"], _request_budget=budget, _save=False)
        try:
            seed = collect("")
            items.update((item["video_id"], item) for item in seed["items"])
            queue = topic_hypotheses(seed["items"])
            used = set()
            for _ in range(options["max_queries"]):
                if not queue:
                    break
                # Keep one detail request in reserve before launching the expensive search.
                with self.service.db() as db:
                    available = options["max_quota_units"] - db.execute("SELECT reserved_units FROM niche_discovery_runs WHERE id=?", (run_id,)).fetchone()[0]
                if available < budget.branch_units(queue[0]["query"], options):
                    diagnostic = "Следующая поисковая ветка не помещается в оставшуюся квоту"
                    break
                hypothesis = queue.pop(0)
                used.add(hypothesis["query"])
                report = collect(hypothesis["query"])
                new_ids = [item["video_id"] for item in report["items"] if item["video_id"] not in items]
                branches.append({**hypothesis, "video_ids": [item["video_id"] for item in report["items"]],
                                 "new_video_ids": new_ids, "stopped": "no_new_observations" if not new_ids else "bounded_depth"})
                items.update((item["video_id"], item) for item in report["items"])
                if report["items"]:
                    cards.append(self._card(hypothesis, report))
                if new_ids:
                    queued = used | {item["query"] for item in queue}
                    queue.extend(topic_hypotheses([item for item in report["items"] if item["video_id"] in new_ids], queued))
        except (ValueError, RuntimeError) as exc:
            diagnostic = str(exc)
            status = "partial" if items else "blocked"
        now = datetime.now(timezone.utc)
        with self.service.db() as db:
            row = db.execute("SELECT * FROM niche_discovery_runs WHERE id=?", (run_id,)).fetchone()
            requests = [{key: value for key, value in dict(request).items() if key not in {"response", "run_id"}}
                        for request in db.execute("SELECT * FROM niche_discovery_requests WHERE run_id=? ORDER BY started", (run_id,))]
        if row["cancelled"]:
            status = "cancelled"
        ready_cards = [card for card in cards if len(card["channel_ids"]) >= 2]
        if cards:
            from .course_feasibility import assess_course
            feasibility = assess_course(self.service, channel_id)
            for card in cards:
                card["production_feasibility"] = feasibility
        if not ready_cards and diagnostic is None:
            diagnostic = "В пределах квоты не найдена карточка с примерами нескольких каналов; автоматический выбор остановлен"
        report = {"id": run_id, "channel_id": channel_id, "source": "youtube_data_api", "observed_at": row["created"],
                  "expires_at": row["expires"], "query": "", "region": options["region"], "language": options["language"],
                  "research_scope": "discovery", "discovery_options": options, "items": list(items.values()), "branches": branches,
                  "evidence_cards": cards, "requests": requests, "reserved_quota_units": row["reserved_units"],
                  "quota_source": QUOTA_SOURCE, "quota_is_money": False, "derived_metrics_enabled": False,
                  "selection_ready": bool(ready_cards) and status == "completed", "status": status, "diagnostic": diagnostic,
                  "completed_at": now.isoformat(), "selection_basis": "Bounded title hypotheses and official search relevance; no demand ranking",
                  "limitations": ["Faceless, audience and creative potential are unverified hypotheses; grouping uses query provenance.",
                                  "No competitor CTR, retention, revenue, growth or anomaly score is inferred.",
                                  "Two distinct channel IDs are a minimum evidence gate, not proof of statistical independence or market demand.",
                                  "Automatic course selection additionally checks the configured production capabilities and candidate requirements."]}
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            # A cancellation can arrive while local capability probes run.
            # Commit selection readiness against the current cancellation state.
            cancelled = db.execute("SELECT cancelled FROM niche_discovery_runs WHERE id=?", (run_id,)).fetchone()[0]
            if cancelled:
                status = "cancelled"
                report.update(status=status, selection_ready=False)
            db.execute("UPDATE niche_discovery_runs SET status=?,report=? WHERE id=?", (status, json.dumps(report, ensure_ascii=False), run_id))
            db.execute("INSERT OR REPLACE INTO niche_research VALUES(?,?,?,?,?)",
                       (run_id, channel_id, report["observed_at"], report["expires_at"], json.dumps(report, ensure_ascii=False)))
            row = db.execute("SELECT * FROM niche_discovery_runs WHERE id=?", (run_id,)).fetchone()
        return self._public(row)

    @staticmethod
    def _card(hypothesis, report):
        items = report["items"]
        return {"id": hashlib.sha256(hypothesis["query"].encode()).hexdigest()[:16], "topic_hypothesis": hypothesis["query"],
                "hypothesis_source_ids": hypothesis["source_video_ids"], "video_ids": [item["video_id"] for item in items],
                "channel_ids": sorted({item["channel_id"] for item in items if item["channel_id"]}),
                "observed_at": report["observed_at"], "expires_at": report["expires_at"],
                "faceless": {"state": "unknown", "confidence": "unverified", "basis": "Metadata only; video was not watched"},
                "format": "unknown", "audience": "unknown", "competition": "unknown", "anomaly": None,
                "creative_option": {"type": "original_narrated_illustration", "status": "proposal", "topic_terms": hypothesis["query"],
                                    "rights": "Create new text and visuals or use explicitly licensed assets; API observations do not grant media rights"},
                "production_feasibility": {"status": "pending_course_requirements"},
                "limitations": ["Search results are a bounded convenience sample, not a census or success probability.",
                                "Common audience/presentation is a hypothesis, not established by lexical overlap."]}
