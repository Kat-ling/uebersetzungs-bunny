"""Paperless-Polling, fortsetzbare Übersetzung und verifizierte Zustellung."""
import fcntl
import hashlib
import json
import os
import signal
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import ablage
import bildtext
import config
import lesefassung
import mailer
from paperless import LIMIT, Paperless, SizeLimit


def initialize(db):
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS activation(since TEXT PRIMARY KEY)")
        if not db.execute("SELECT 1 FROM activation").fetchone():
            db.execute("INSERT INTO activation VALUES(?)",(datetime.now(timezone.utc).isoformat(),))
        db.execute("CREATE TABLE IF NOT EXISTS calls(day TEXT, usage TEXT)")
        db.execute("CREATE INDEX IF NOT EXISTS call_day ON calls(day)")
        db.execute("CREATE TABLE IF NOT EXISTS reviewed(doc INTEGER PRIMARY KEY)")
        db.execute("""CREATE TABLE IF NOT EXISTS mail(doc INTEGER PRIMARY KEY,name TEXT,title TEXT,
            link TEXT,recipient TEXT,greeting TEXT,ready REAL,state TEXT,msgid TEXT)""")
    return datetime.fromisoformat(db.execute("SELECT since FROM activation").fetchone()[0])


def bind_instance(db,cfg):
    # Keine Tokens speichern. Rotation von Zugangsdaten bleibt möglich.
    identity = (cfg["paperless_url"],cfg["sender"])
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS instance(
            id INTEGER PRIMARY KEY CHECK(id=1), paperless TEXT, sender TEXT)""")
        db.execute("INSERT OR IGNORE INTO instance VALUES(1,?,?)",identity)
        if db.execute("SELECT paperless,sender FROM instance WHERE id=1").fetchone() != identity:
            raise ValueError("Für dieses Quellsystem oder diesen Absender einen neuen Datenordner verwenden.")


def api_callback(db,cfg):
    def ask(prompt,content,properties):
        day = datetime.now(timezone.utc).date().isoformat()
        with db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT count(*) FROM calls WHERE day=?",(day,)).fetchone()[0] >= cfg["daily_limit"]:
                raise bildtext.Tageslimit()
            ident = db.execute("INSERT INTO calls(day) VALUES(?)",(day,)).lastrowid
        def record(usage):
            counts = {k:usage.get(k,0) for k in ("input_tokens","output_tokens")}
            with db:
                db.execute("UPDATE calls SET usage=? WHERE rowid=?",(json.dumps(counts),ident))
        return bildtext.request(cfg["openai_key"],prompt,content,properties,model=cfg["model"],usage=record)
    return ask


def process(home,db,cfg,api,row,review_tag):
    doc = int(row["id"])
    data = api.read(f"documents/{doc}/download/?original=true", LIMIT)
    digest = hashlib.sha256(data).hexdigest()
    mode = "text" if cfg.get("use_text_layer",False) else "bild"
    folder = home / (mode + "-" + digest)
    folder.mkdir(mode=0o700,exist_ok=True)
    with closing(sqlite3.connect(folder/"stages.sqlite3")) as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS result(lang TEXT, pdf BLOB)")
        saved = cache.execute("SELECT lang,pdf FROM result").fetchone()
        if saved:
            lang,output = saved
        else:
            _,lang,output = lesefassung.document(data,cache,api_callback(db,cfg),
                                                   use_text_layer=cfg.get("use_text_layer",False))
            with cache:
                cache.execute("INSERT INTO result VALUES(?,?)",(lang,output))
    title = row.get("title") or f"Dokument {doc}"
    original = row.get("original_file_name") or row.get("original_filename") or title
    name,_ = ablage.deliver(db,cfg["cloud_host"],cfg["code"],output,
                            hashlib.sha256(output).hexdigest(),original,lang,doc,cfg["cloud_token"])
    if review_tag in row["tags"]:
        api.ensure_review_tag(doc,review_tag,False)
    with db:
        db.execute("INSERT INTO mail VALUES(?,?,?,?,?,?,?,'ready',NULL)",
                   (doc,name,title,cfg["folder_link"],cfg["recipient"],cfg["greeting"],time.time()))


def poll(home,db,cfg,api,since,stop):
    tags = list(api.rows("tags/?page_size=100"))
    def tag(name):
        ids = [int(t["id"]) for t in tags if t["name"]==name]
        if len(ids)!=1:
            raise ValueError("Erforderlicher Paperless-Tag fehlt oder ist mehrdeutig.")
        return ids[0]
    incoming,review = tag("Bunny-Eingang"),tag("Bunny-Prüfen")
    for row in api.rows(f"documents/?tags__id__all={incoming}&ordering=id&page_size=100"):
        if stop.is_set():
            return
        doc = int(row["id"])
        if incoming not in row["tags"] or datetime.fromisoformat(row["added"]) < since:
            continue
        if db.execute("SELECT doc FROM mail WHERE doc=? UNION SELECT doc FROM reviewed WHERE doc=?",(doc,doc)).fetchone():
            continue
        try:
            process(home,db,cfg,api,row,review)
        except bildtext.Tageslimit:
            break
        except (bildtext.Review,SizeLimit):
            api.ensure_review_tag(doc,review)
            with db:
                db.execute("INSERT OR IGNORE INTO reviewed VALUES(?)",(doc,))
        except (OSError,ValueError) as exc:
            print("Dokument offen:",doc,type(exc).__name__,flush=True)


def main():
    os.umask(0o077)
    home = Path(os.environ["STATE_DIRECTORY"])
    if tuple(bildtext.pdf.mupdf_version_tuple) <= (1,28,5):
        raise SystemExit("MuPDF aktualisieren (CVE-2026-112036).")
    cfg = config.load()
    if cfg.get("storage_uuid"):
        actual = subprocess.check_output(["findmnt","-rn","-T",str(home),"-o","UUID"],text=True).strip()
        if actual != cfg["storage_uuid"]:
            raise ValueError("Falscher Datenträger.")
    api = Paperless(cfg["paperless_url"],cfg["paperless_token"])
    stop = threading.Event()
    signal.signal(signal.SIGTERM,lambda *_:stop.set())
    with (home/"worker.lock").open("a") as lock, closing(sqlite3.connect(home/"queue.sqlite3")) as db:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        bind_instance(db,cfg)
        since = initialize(db)
        while not stop.is_set():
            for task in (lambda:poll(home,db,cfg,api,since,stop),lambda:mailer.flush(db,cfg)):
                try:
                    task()
                except Exception as exc:
                    print("Durchlauf offen:",type(exc).__name__,flush=True)
            stop.wait(60)


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit("Dienst angehalten: "+type(exc).__name__) from None
