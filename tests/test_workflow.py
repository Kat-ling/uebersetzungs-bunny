"""Offline-Nachweis mit echter Raster-PDF, OCR und PDF-Ausgabe."""
import unicodedata
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import pymupdf as pdf
import ablage
import bildtext
import lesefassung
import mailer
import worker

SCAN = Path(__file__).resolve().parents[1] / "demo/prova_IT.pdf"
SOURCE = ["Laboratorio delle nuvole", "Prova di lettura", "Sul tavolo ci sono 12 cubi blu.",
          "La sala apre alle ore 9.", "Il laboratorio chiude alle ore 16."]
TARGET = ["Wolkenlabor", "Leseprobe", "Auf dem Tisch liegen 12 blaue Würfel.",
          "Der Raum öffnet um 9 Uhr.", "Das Labor schließt um 16 Uhr."]


def reference_response(key,prompt,content,schema,*,model,usage):
    usage({"input_tokens":10,"output_tokens":10})
    if "absatz" in schema:
        hint = content[-1]["text"]
        for fragment in ("nuvole", "12 cubi blu", "ore 9", "ore 16"):
            assert fragment in hint
        return {"absatz":SOURCE}
    if "sprache" in schema:
        return {"sprache":"it"}
    paragraphs = json.loads(content[0]["text"])["Quellabsätze"]
    return {k:TARGET[SOURCE.index(v)] for k,v in paragraphs.items()}


class Workflow(unittest.TestCase):
    def test_delivery(self):
        data = SCAN.read_bytes()
        with pdf.open(stream=data) as original:
            self.assertFalse(original[0].get_text())
            self.assertEqual(len(original[0].get_images()),1)
        cfg = dict(openai_key="demo",model="demo",daily_limit=10,cloud_host="api.pcloud.com",
                   code="demo",cloud_token="demo",recipient="post@example.org",greeting="Guten Tag,",
                   folder_link="https://example.org/demo",sender="bunny@example.org",
                   smtp_host="smtp.example.org",smtp_user="demo",smtp_password="demo")
        files = []
        outputs = []
        def cloud(host,method,params,body=None,headers=None):
            if method == "showpublink":
                return {"metadata":{"isfolder":True,"folderid":1,"name":"Demo","contents":files}}
            if method == "uploadfile":
                outputs.append(body)
                item = dict(name=params["filename"],size=len(body),fileid=10,isfolder=False)
                files.append(item)
                return {"metadata":[item]}
            self.assertEqual(method,"getpublinkdownload")
            return {"hosts":["download.pcloud.com"],"path":"/demo"}
        api = Mock()
        api.read.return_value = data
        docs = [dict(id=11,tags=[1],title="Laboratorio delle nuvole",
                     original_file_name="prova.pdf",added=datetime.now(timezone.utc).isoformat())]
        api.rows.side_effect = lambda path: ([dict(id=1,name="Bunny-Eingang"),dict(id=2,name="Bunny-Prüfen")]
                                              if path.startswith("tags/") else docs)
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db, \
             patch.object(bildtext,"request",side_effect=reference_response) as model, \
             patch.object(ablage.pc,"api",side_effect=cloud), \
             patch.object(ablage.pc,"request",side_effect=lambda *a:outputs[-1]), \
             patch.object(mailer.smtplib,"SMTP_SSL") as smtp:
            worker.initialize(db)
            since = datetime.fromtimestamp(0,timezone.utc)
            for _ in range(2):
                worker.poll(Path(tmp),db,cfg,api,since,threading.Event())
            self.assertEqual(model.call_count,3)
            self.assertEqual(len(outputs),1)
            with pdf.open(stream=outputs[0]) as result:
                text = "".join(p.get_text() for p in result)
                self.assertTrue(all(line in unicodedata.normalize("NFKC",text) for line in TARGET))
                self.assertFalse(any(page.first_annot for page in result))
            self.assertEqual(files[0]["name"],"prova_DE.pdf")
            db.execute("UPDATE mail SET ready=0")
            mailer.flush(db,cfg)
            mailer.flush(db,cfg)
            send = smtp.return_value.__enter__.return_value.send_message
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0]["To"],cfg["recipient"])
            self.assertEqual(db.execute("SELECT state FROM mail").fetchone()[0],"sent")

    def test_umbrechen(self):
        with pdf.open(stream=lesefassung.render([["Langer Text. "*1200,"Schlussmarke"]],"it")) as result:
            self.assertGreater(len(result),1)
            self.assertIn("Schlussmarke",result[-1].get_text())

    def test_tageslimit(self):
        with closing(sqlite3.connect(":memory:")) as db, patch.object(bildtext,"request",return_value={}) as model:
            worker.initialize(db)
            ask=worker.api_callback(db,dict(daily_limit=1,openai_key="demo",model="demo"))
            ask("",[],{})
            with self.assertRaises(bildtext.Tageslimit):
                ask("",[],{})
            self.assertEqual(model.call_count,1)

class Privacy(unittest.TestCase):
    def test_hidden_text(self):
        with pdf.open() as doc:
            page = doc.new_page()
            page.insert_text((40,80),"INVISIBLE-CANARY",render_mode=3)
            page.insert_text((40,140),"Il circolo apre alle ore 9.",fontsize=20)
            self.assertIn("INVISIBLE-CANARY",page.get_text())
            def inspect(prompt,content,schema):
                self.assertNotIn("CANARY",content[-1]["text"])
                self.assertIn("ore 9",content[-1]["text"])
                return {"absatz":["Il circolo apre alle ore 9."]}
            with patch.object(lesefassung,"digital",side_effect=AssertionError):
                self.assertEqual(lesefassung.source_page(page,inspect),["Il circolo apre alle ore 9."])

    def test_no_external_paperless_request(self):
        api=worker.Paperless("https://paperless.example.org/api/","demo")
        api.client=Mock()
        with self.assertRaises(ValueError):
            api.read("https://other.example.org/api/documents/",100)
        api.client.open.assert_not_called()

    def test_reverse_language(self):
        pages = ["Die Werkstatt hat heute geöffnet."]
        with pdf.open() as src, closing(sqlite3.connect(":memory:")) as db:
            src.new_page().insert_text((50,80),pages[0])
            def respond(prompt,content,schema):
                if "sprache" in schema:
                    return {"sprache":"de"}
                self.assertIn("Italienisch",prompt)
                return {"1":"Il laboratorio è aperto oggi."}
            source,lang,data = lesefassung.document(src.tobytes(),db,respond,use_text_layer=True)
            self.assertEqual((source,lang),("de","it"))
            with pdf.open(stream=data) as result:
                self.assertIn("Il laboratorio è aperto oggi.",result[0].get_text())

    def test_instance_scope(self):
        with closing(sqlite3.connect(":memory:")) as db:
            cfg=dict(paperless_url="https://one.example.org/api/",sender="demo@example.org")
            worker.bind_instance(db,cfg)
            worker.bind_instance(db,cfg)
            cfg["paperless_url"]="https://two.example.org/api/"
            with self.assertRaises(ValueError):
                worker.bind_instance(db,cfg)

    def test_unclear_mail_acceptance(self):
        with closing(sqlite3.connect(":memory:")) as db, patch.object(mailer.smtplib,"SMTP_SSL") as smtp:
            worker.initialize(db)
            db.execute("INSERT INTO mail VALUES(1,'doc.pdf','Demo','https://example.org','post@example.org','Hallo',0,'ready',NULL)")
            send = smtp.return_value.__enter__.return_value.send_message
            send.side_effect=ConnectionResetError()
            cfg=dict(sender="bunny@example.org",smtp_host="smtp.example.org",smtp_user="demo",smtp_password="demo")
            with self.assertRaises(ConnectionResetError):
                mailer.flush(db,cfg)
            mailer.flush(db,cfg)
            send.assert_called_once()
            self.assertEqual(db.execute("SELECT state FROM mail").fetchone()[0],"pending")
