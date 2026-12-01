"""在沙箱网络策略内下载网页；逐次校验重定向，不读取宿主网络。"""

FETCH_SCRIPT = r"""
import json, sys, urllib.request, urllib.parse

args = json.loads(sys.argv[1])
def validate(url):
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme not in ('http','https') or parsed.username or parsed.password
        or parsed.hostname not in args['hosts'] or parsed.port not in (None,80,443)):
        raise ValueError('URL or redirect is outside the network allowlist')

class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        validate(new_url)
        return super().redirect_request(request, response, code, message, headers, new_url)

try:
    validate(args['url'])
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),Redirects())
    request=urllib.request.Request(args['url'],headers={'User-Agent':'chapterflow/0.1'})
    with opener.open(request,timeout=args['timeout']) as response:
        body=response.read(2_000_001)
        if len(body)>2_000_000: raise ValueError('Response exceeds the 2 MB download limit')
        encoding=response.headers.get_content_charset() or 'utf-8'
        result={'text':body.decode(encoding,errors='replace'),
                'content_type':response.headers.get('Content-Type','').lower(), 'url':response.url}
    print(json.dumps(result,ensure_ascii=False))
except Exception as error:
    print(json.dumps({'error':str(error)},ensure_ascii=False))
"""
