"""Keep literal loopback service traffic local, preserving remote proxy use."""
import urllib.parse
import urllib.request


def urlopen(request, **kwargs):
    url=request.full_url if isinstance(request,urllib.request.Request) else request
    if urllib.parse.urlsplit(url).hostname in ('127.0.0.1','localhost','::1'):
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request,**kwargs)
    return urllib.request.urlopen(request,**kwargs)
