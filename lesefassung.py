"""Lesefassung: Quellabsätze, dokumentweite Sprachwahl, fließender PDF-Satz."""
import csv
import html
import io
import json
import re
import subprocess
from collections import Counter
import pymupdf as pdf
import bildtext

def local_ocr(page):
    scale=min(4,3300/max(page.rect.width,page.rect.height))
    pix=page.get_pixmap(matrix=pdf.Matrix(scale,scale),alpha=False)
    try:
        run=subprocess.run(["tesseract","stdin","stdout","-l","ita+deu+eng","tsv"],
                           input=pix.tobytes("png"),capture_output=True,timeout=120,check=True)
    except (OSError,subprocess.SubprocessError):
        return [],0
    chunks={}
    scores=[]
    for row in csv.DictReader(io.StringIO(run.stdout.decode()),delimiter="\t",quoting=csv.QUOTE_NONE):
        word=(row["text"] or "").strip()
        if row["level"]=="5" and word:
            group=(row["block_num"],row["par_num"])
            chunks.setdefault(group,[]).append(word)
            scores.append(float(row["conf"]))
    return [" ".join(words) for words in chunks.values()],sum(scores)/max(len(scores),1)


def digital(page):
    blocks=[b[4].strip() for b in page.get_text("blocks") if b[6]==0 and b[4].strip()]
    rects=[pdf.Rect(b[:4]) for b in page.get_text("blocks") if b[6]==0 and b[4].strip()]
    columns=any(a.x1<=b.x0 and min(a.y1,b.y1)-max(a.y0,b.y0)>4
                for a in rects for b in rects)
    return [" ".join(b.splitlines()) for b in blocks],columns


def numbered(chunks):
    return {str(i):text for i,text in enumerate(chunks,1)}


def source_page(page,ask,ocr=local_ocr,*,use_text_layer=False):
    native,columns=digital(page) if use_text_layer else ([],False)
    text="\n\n".join(native)
    area=page.rect.get_area()
    images=page.get_image_info()
    covered=sum((pdf.Rect(i["bbox"]) & page.rect).get_area() for i in images)
    scan=covered>.12*area or not text.strip()
    complex_page=columns or page.rotation or bool(page.get_drawings()) or "\ufffd" in text
    if not scan and not complex_page:
        return native
    hints,score=ocr(page) if scan else ([],0)
    # Solide, einfache Scans ohne widersprüchliche Teil-Textebene lokal lesen.
    if scan and not native and not complex_page and score>=94 and len(hints)<=4 and hints:
        if not any(re.search(r"\d",part) for part in hints):
            return hints
    content=[{"type":"input_image","detail":"high","image_url":"data:image/jpeg;base64,"+bildtext.bild(page)},
             {"type":"input_text","text":"Digitale Textebene und lokale OCR als Lesehilfe:\n"+
              (text[:10000]+"\n"+"\n\n".join(hints)[:24000])}]
    result=ask("Transkribiere den gesamten sichtbaren Text in der ORIGINALSPRACHE. Das Bild ist maßgeblich. "
        "Lies Spalten in sinnvoller Reihenfolge. Gib Überschriften, Absätze und Listeneinträge einzeln aus. "
        "Tabellen zeilenweise; trenne Zellen durch Tabulatoren. Kopfzeilen und Stempel einschließen. "
        "Erhalte Namen, Zahlen, Rollen, Zitate und Verneinungen. Unleserliches als [unleserlich] kennzeichnen. "
        "Keine Zusammenfassung. Bei einer leeren Seite gib ein leeres Array aus.",content,
        {"absatz":{"type":"array","items":{"type":"string"}}})
    parts=[s.strip() for s in result["absatz"] if s.strip()]
    if not parts and (hints or native):
        raise ValueError("Transkription trotz erkanntem Text leer.")
    return parts


def translated_batches(paragraphs,lang,ask,db,n,previous,following):
    translated=[]
    batch=[]
    def finish():
        fields=numbered(batch)
        def send():
            reply=ask(f"Übersetze jeden nummerierten Quellabsatz vollständig ins {bildtext.NAMES[lang]}. "
                "Liefere für jede ID genau ihren Absatz, Zusammenhänge über Absätze und Seiten beachten. "
                "Kontext nur zur Orientierung. Keine Kürzungen oder Kommentare. Namen, Zuschreibungen, "
                "Verneinungen, Daten und Zahlen prüfen. Tabellenzellen durch Tabulatoren trennen. "
                "Bestehenden Zielsprachentext bewahren.",[{"type":"input_text","text":json.dumps(
                    {"Kontext davor":(translated[-1] if translated else previous)[-700:],
                     "Quellabsätze":fields,"Kontext danach":following[:700]},ensure_ascii=False)}],
                {k:{"type":"string"} for k in fields})
            if set(reply)!=set(fields) or any(not reply[k].strip() for k in fields):
                raise ValueError("Übersetzung enthält nicht alle Absätze.")
            return reply
        def checked():
            reply=bildtext.stage(db,n,f"entwurf-{lang}-{len(translated)}",lambda:None,send)
            suspicious={k:fields[k] for k in fields
                        if Counter(re.findall(r"\d+",fields[k]))!=Counter(re.findall(r"\d+",reply[k]))
                        or (len(fields[k])>200 and len(reply[k])<len(fields[k])*.35)}
            if suspicious:
                corrected=ask(f"Prüfe die Entwürfe anhand der Quelle. Gib für jede ID die beste vollständige "
                    f"Übersetzung auf {bildtext.NAMES[lang]} aus. Alle Zahlen, Datumsangaben, Aussagen und "
                    "Negationen bewahren. Keine Erläuterung. Stimmt der Entwurf, gib ihn unverändert zurück.",
                    [{"type":"input_text","text":json.dumps({k:[src,reply[k]] for k,src in suspicious.items()},
                    ensure_ascii=False)}],{k:{"type":"string"} for k in suspicious})
                for k in suspicious:
                    if corrected.get(k,"").strip():reply[k]=corrected[k]
            return [reply[k].strip() for k in fields]
        translated.extend(bildtext.stage(db,n,f"lesen-{lang}-{len(translated)}",lambda:None,checked))
        batch.clear()
    for para in paragraphs:
        # Lange native Textblöcke an Wortgrenzen auf mehrere Anfragen verteilen.
        words=re.findall(r"\S+\s*",para)
        segments=[]
        part=""
        for w in words:
            if part and len(part)+len(w)>6500:
                segments.append(part.rstrip());part=""
            part+=w
        if part:segments.append(part.rstrip())
        for segment in segments:
            if batch and (len(batch)>=40 or sum(map(len,batch))+len(segment)>8000):
                finish()
            batch.append(segment)
    if batch:finish()
    return translated


def render(pages,lang):
    stream=io.BytesIO()
    writer=pdf.DocumentWriter(stream)
    for n,paragraphs in enumerate(pages,1):
        title=("Originalseite" if lang=="de" else "Pagina originale")+f" {n}"
        body=["<h3>"+title+"</h3>"]
        table=False
        for p in paragraphs or [("[Leere Seite]" if lang=="de" else "[Pagina vuota]")]:
            if "\t" in p:
                if not table:body.append("<table>");table=True
                body.append("<tr>"+"".join("<td>"+html.escape(c)+"</td>" for c in p.split("\t"))+"</tr>")
            else:
                if table:body.append("</table>");table=False
                body.append("<p>"+html.escape(p).replace("\n","<br>")+"</p>")
        if table:body.append("</table>")
        story=pdf.Story(html="".join(body),user_css="body{font-family:sans-serif;font-size:11pt;line-height:1.3}h3{font-size:10pt;color:#44566b}p{margin:0 0 8pt}td{padding:3pt;border-bottom:0.4pt solid #999}")
        more=True
        page_count = 0
        while more:
            page_count += 1
            if page_count > 100:
                raise bildtext.Review("Ausgabeseitenlimit erreicht.")
            device=writer.begin_page(pdf.paper_rect("a4"))
            more,used=story.place(pdf.Rect(42,43,553,795))
            if more and pdf.Rect(used).height<1:
                raise ValueError("Absatz lässt sich nicht umbrechen.")
            story.draw(device)
            writer.end_page()
    writer.close()
    return stream.getvalue()


def document(data,db,ask,*,use_text_layer=False):
    bildtext.setup(db)
    def ocr(p):
        return bildtext.stage(db,p.number+1,"lokale-ocr",lambda:None,lambda:local_ocr(p))
    with bildtext.open_source(data) as doc:
        pages=[bildtext.stage(db,p.number+1,"quelle",lambda:None,lambda:source_page(p,ask,ocr,use_text_layer=use_text_layer)) for p in doc]
    excerpts=[]
    for parts in pages:
        t=" ".join(parts)
        if t:excerpts.append(t[:500]+(t[-400:] if len(t)>500 else ""))
    if not excerpts:
        raise bildtext.Review("Kein lesbarer Text im Dokument.")
    def classify():
        return ask("Erkenne die überwiegende Dokumentsprache anhand der Auszüge aller Seiten. "
            "Bei Gleichstand oder Unsicherheit: unklar.",[{"type":"input_text","text":json.dumps(excerpts,ensure_ascii=False)}],
            {"sprache":{"type":"string","enum":["de","it","unklar"]}})["sprache"]
    source=bildtext.stage(db,0,"sprache",lambda:None,classify)
    if source not in ("de", "it"):
        raise bildtext.Review("Quellsprache nicht eindeutig.")
    lang="it" if source=="de" else "de"
    out=[]
    for i,parts in enumerate(pages):
        before=" ".join(pages[i-1][-2:]) if i else ""
        after=" ".join(pages[i+1][:2]) if i+1<len(pages) else ""
        out.append(translated_batches(parts,lang,ask,db,i+1,before,after))
        print(f"Lesefassung: Originalseite {i+1}/{len(pages)} bereit.",flush=True)
    return source,lang,render(out,lang)
