import http.client
import json
import re
from contextlib import closing
from urllib.parse import urlencode

LIMIT=32*1024*1024

def request(host,path,body=None,headers=None):
    if not (host in ("api.pcloud.com","eapi.pcloud.com") or re.fullmatch(r"[a-z0-9-]+(?:[.][a-z0-9-]+)*[.]pcloud[.]com",host)):
        raise ValueError("Unbekannter pCloud-Host.")
    with closing(http.client.HTTPSConnection(host,timeout=45)) as c:
        c.request("PUT" if body is not None else "GET",path,body=body,headers=headers or {})
        r=c.getresponse()
        if r.status!=200:
            raise ValueError(f"pCloud HTTP {r.status}")
        data=r.read(LIMIT+1)
        if len(data)>LIMIT:
            raise ValueError("Antwort über dem Testlimit.")
        return data


class UploadRejected(ValueError):
    pass


def api(host,method,params,body=None,headers=None):
    reply=json.loads(request(host,"/"+method+"?"+urlencode(params),body,headers))
    if method == "uploadfile" and reply["result"] in (1000,2000,2001,2003,2005,2008,2009,7002,7004,7007,7008):
        raise UploadRejected(f"{method}: pCloud hat den Upload abgelehnt ({reply['result']}).")
    if reply["result"]!=0:
        raise ValueError(f"{method}: pCloud-Code {reply['result']}")
    return reply


