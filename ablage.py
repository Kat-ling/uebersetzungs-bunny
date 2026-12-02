"""Bestätigte pCloud-Zustellung mit wiederauffindbaren Datei-IDs."""
from pathlib import Path
import hashlib
import re
import unicodedata
import time
import cloud as pc


def names(original, lang, doc):
    base=re.sub(r"\.(pdf|png|jpe?g|tiff?|webp)$","",original,flags=re.I)
    base=unicodedata.normalize("NFC",re.sub(r'[\x00-\x1f<>:"/\\|?*]',"_",base)).strip(" .")
    base=base.encode("utf8")[:190].decode("utf8","ignore").rstrip(" .") or f"Dokument {doc}"
    i=1
    while True:
        yield base+("" if i==1 else f" ({i})")+f"_{lang.upper()}.pdf"
        i+=1


def snapshot(host,code):
    root=pc.api(host,"showpublink",{"code":code})["metadata"]
    if not root.get("isfolder"):
        raise ValueError("Leselink zeigt auf keinen Ordner.")
    stack=[(root,root["name"])]
    files=[]
    while stack:
        folder,path=stack.pop()
        for item in folder["contents"]:
            if item["isfolder"]:
                stack.append((item,path+"/"+item["name"]))
            else:
                files.append((item,path))
    return root,files


def matches(host,code,item,data,digest):
    if item["size"]!=len(data):
        return False
    link=pc.api(host,"getpublinkdownload",{"code":code,"fileid":item["fileid"]})
    return hashlib.sha256(pc.request(link["hosts"][0],link["path"])).hexdigest()==digest


def deliver(db,host,code,data,digest,original,lang,doc,token):
    db.execute("""CREATE TABLE IF NOT EXISTS placements(
        digest TEXT, requested TEXT, mode TEXT, name TEXT, fileid INTEGER, state TEXT,
        PRIMARY KEY(digest,requested,mode))""")
    root,files=snapshot(host,code)
    candidates=names(original,lang,doc)
    requested=next(candidates)
    key=(digest,requested,str(root["folderid"]))
    row=db.execute("SELECT name,fileid,state FROM placements WHERE digest=? AND requested=? AND mode=?",key).fetchone()
    def save(name,fileid,state):
        with db:
            db.execute("INSERT OR REPLACE INTO placements VALUES(?,?,?,?,?,?)",(*key,name,fileid,state))
    name=row[0] if row and row[2]!="verified" else requested
    by_id={item["fileid"]:(item,path) for item,path in files}
    if row and row[1] in by_id:
        item,path=by_id[row[1]]
        if matches(host,code,item,data,digest):
            save(item["name"],item["fileid"],"verified")
            return item["name"],path
    def by_name(files,name):
        return [(i,p) for i,p in files if i["name"].casefold()==name.casefold()
                and p==root["name"]]
    while True:
        hits=by_name(files,name)
        for item,path in hits:
            if matches(host,code,item,data,digest):
                save(item["name"],item["fileid"],"verified")
                return item["name"],path
        if row and row[2]=="pending":
            raise ValueError("Uploadstatus offen; pCloud-Bestätigung ausstehend.")
        if not hits:
            break
        name=next(candidates)
    save(name,None,"pending")
    params={"filename":name,"nopartial":1}
    headers={"Content-Type":"application/pdf"}
    params.update(folderid=root["folderid"],renameifexists=1)
    headers["Authorization"]="Bearer "+token
    try:
        result=pc.api(host,"uploadfile",params,data,headers)
    except pc.UploadRejected:
        save(name,None,"retry")
        raise
    meta=result.get("metadata",[])
    if isinstance(meta,list) and len(meta)==1:
        item=meta[0]
        name=item["name"]
        save(name,item["fileid"],"pending")
    for delay in (0,2,5,10):
        if delay:time.sleep(delay)
        _,files=snapshot(host,code)
        for item,path in by_name(files,name):
            if matches(host,code,item,data,digest):
                save(item["name"],item["fileid"],"verified")
                return item["name"],path
    raise ValueError("Upload angenommen, Bestätigung im freigegebenen Ordner steht aus.")
