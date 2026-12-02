"""Empfänger und Gruß werden beim Einreihen festgelegt."""
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from html import escape


def flush(db, cfg):
    groups = db.execute("""SELECT DISTINCT recipient,greeting FROM mail
                           WHERE state='ready'""").fetchall()
    for recipient, greeting in groups:
        rows = db.execute("""SELECT doc,name,title,link,ready FROM mail
            WHERE state='ready' AND recipient=? AND greeting=? ORDER BY ready,doc""",
            (recipient,greeting)).fetchall()
        group = [rows[0]]
        for row in rows[1:]:
            if row[4] - group[-1][4] > 300:
                break
            group.append(row)
        if time.time() - group[-1][4] < 300:
            continue
        msg = EmailMessage()
        msg["From"], msg["To"] = cfg["sender"], recipient
        msg["Subject"] = ("Übersetzungs-Bunny - deine Übersetzung ist da!" if len(group)==1
                          else "Übersetzungs-Bunny - deine Übersetzungen sind da!")
        msg["Date"] = formatdate(localtime=True)
        mid = make_msgid(domain=cfg["sender"].split("@")[1])
        msg["Message-ID"] = mid
        intro = "Dein Übersetzungs-Bunny war fleißig!"
        lines = [greeting, "", intro, ""]
        body = [f"<p>{escape(greeting)}</p><p>{intro}</p>"]
        for _, name, title, link, _ in group:
            lines.extend([title, name, link, ""])
            body.append(f'<p><b>{escape(title)}</b><br>{escape(name)}<br>'
                        f'<a href="{escape(link,quote=True)}">In pCloud öffnen</a></p>')
        lines.append("Liebe Grüße und a presto! Dein Übersetzungs-Bunny")
        body.append("<p>Liebe Grüße und <em>a presto!</em><br>Dein Übersetzungs-Bunny</p>")
        msg.set_content("\n".join(lines))
        msg.add_alternative("".join(body), subtype="html")
        with smtplib.SMTP_SSL(cfg["smtp_host"],465,timeout=45,context=ssl.create_default_context()) as server:
            server.login(cfg["smtp_user"],cfg["smtp_password"])
            with db:
                db.executemany("UPDATE mail SET state='pending',msgid=? WHERE doc=?",
                               [(mid,r[0]) for r in group])
            try:
                server.send_message(msg)
            except (smtplib.SMTPRecipientsRefused,smtplib.SMTPSenderRefused,smtplib.SMTPDataError):
                with db:
                    db.execute("UPDATE mail SET state='ready' WHERE msgid=?",(mid,))
                raise
            with db:
                db.execute("UPDATE mail SET state='sent' WHERE msgid=?",(mid,))
