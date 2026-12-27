"""Anonymous, bounded public web reading. No AI endpoints, accounts, cookies or API keys."""
import html, http.client, ipaddress, os, re, socket, ssl, subprocess
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlsplit,urlunsplit,urljoin,quote_plus,parse_qs
import base64
import task_local as tasks

MAX_BYTES=600000
MAX_TEXT=7000
BLOCKED_HOSTS=("deepseek.com","chatgpt.com","openai.com","claude.ai","anthropic.com","gemini.google.com","copilot.microsoft.com","kimi.com","moonshot.cn","tongyi.aliyun.com","qianwen.com","doubao.com","chatglm.cn","poe.com","perplexity.ai")
RESTRICT=re.compile(r"(?:^|/)(?:login|signin|sign-in|oauth|auth|account|checkout|payment|billing|api|chat|subscribe)(?:/|$)",re.I)

class WebError(RuntimeError):pass

def clean_url(value):
    safe=tasks.safe_web_url(value)
    if not safe:raise WebError("只支持明确的 HTTP/HTTPS 公共网址")
    p=urlsplit(safe)
    host=p.hostname.casefold().rstrip(".")
    if any(host==x or host.endswith("."+x) for x in BLOCKED_HOSTS) or RESTRICT.search(p.path):
        raise WebError("第三方 AI/API、登录、账户或付费页面不进行自动请求，避免消耗额度")
    if p.port not in (None,80,443):raise WebError("仅支持标准公网 HTTP/HTTPS 端口")
    if host=="localhost" or "." not in host:raise WebError("拒绝非公网主机")
    try:ip=ipaddress.ip_address(host)
    except ValueError:ip=None
    if ip is not None and (not ip.is_global or ip.is_multicast or ip.is_reserved):raise WebError("拒绝访问内网或保留地址")
    if p.query and re.search(r"(?:^|&)(?:token|access_token|api_key|key|password|session|auth|code)=",p.query,re.I):
        raise WebError("拒绝含凭据或账户签名的网址")
    return urlunsplit((p.scheme,p.netloc,p.path or "/",p.query,""))

def public_addresses(host,port,resolve=socket.getaddrinfo):
    try:rows=resolve(host,port,type=socket.SOCK_STREAM)
    except OSError as exc:raise WebError("公网域名解析失败") from exc
    out=[]
    for row in rows:
        ip=ipaddress.ip_address(row[4][0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise WebError("拒绝访问内网、回环或保留地址")
        if str(ip) not in out:out.append(str(ip))
    if not out:raise WebError("没有可访问的公网地址")
    return out

class _PinnedHTTPS(http.client.HTTPSConnection):
    """Connect to the exact validated IP while preserving TLS SNI/hostname checks."""
    def __init__(self,host,port,ip,timeout):
        super().__init__(host,port=port,timeout=timeout,context=ssl.create_default_context())
        self.ip=ip
    def connect(self):
        raw=socket.create_connection((self.ip,self.port),self.timeout)
        try:self.sock=self._context.wrap_socket(raw,server_hostname=self.host)
        except BaseException:raw.close();raise

class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self,host,port,ip,timeout):
        super().__init__(host,port=port,timeout=timeout);self.ip=ip
    def connect(self):self.sock=socket.create_connection((self.ip,self.port),self.timeout)

def _windows_get(url,host,port,ip,cancelled):
    # The inbox Windows curl uses Schannel's native trust store, unlike some
    # Python installations. No -k, no credentials, no config, no proxy,
    # no redirect following, and the destination IP is pinned.
    exe=Path(os.environ.get("SystemRoot",r"C:\\Windows"))/"System32"/"curl.exe"
    if not exe.is_file():return None
    if cancelled():raise WebError("已停止")
    address="["+ip+"]" if ":" in ip else ip
    args=[str(exe),"--disable","--silent","--show-error","--max-time","12",
          "--connect-timeout","6","--max-filesize",str(MAX_BYTES),"--noproxy","*","--proto","=http,https",
          "--max-redirs","0","--resolve",host+":"+str(port)+":"+address,
          "--request","GET","--header","Accept: text/html,text/plain;q=0.9",
          "--header","Accept-Encoding: identity","--user-agent","ZDesk-Local/1.0 public-document-reader",
          "--include","--",url]
    try:r=subprocess.run(args,capture_output=True,timeout=14,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except (OSError,subprocess.TimeoutExpired) as exc:raise WebError("公开网页连接超时") from exc
    if cancelled():raise WebError("已停止")
    if r.returncode:raise WebError("公开网页访问失败，未绕过 TLS、访问限制或证书检查")
    head,sep,body=r.stdout.partition(b"\r\n\r\n")
    if not sep:raise WebError("未获得有效 HTTP 响应")
    lines=head.decode("iso-8859-1").splitlines()
    match=re.match(r"HTTP/[^ ]+ (\d{3})",lines[0])
    if not match:raise WebError("无效 HTTP 响应")
    headers={}
    for line in lines[1:]:
        if ":" in line:
            k,v=line.split(":",1);headers[k.casefold()]=v.strip()
    if len(body)>MAX_BYTES:raise WebError("网页超出安全读取大小")
    return int(match[1]),headers,body

def get_once(url,cancelled=lambda:False):
    p=urlsplit(url);port=p.port or (443 if p.scheme=="https" else 80)
    addresses=public_addresses(p.hostname,port)
    last=None
    for ip in addresses[:2]:
        if cancelled():raise WebError("已停止")
        if os.name=="nt":
            native=_windows_get(url,p.hostname,port,ip,cancelled)
            if native is not None:
                status,headers,body=native
                if status in (301,302,303,307,308):return status,headers,b""
                if status!=200:raise WebError("公开网页 HTTP %d，停止而不是绕过限制"%status)
                if not headers.get("content-type","").lower().startswith(("text/html","text/plain","application/xhtml+xml")):raise WebError("仅允许公开 HTML 或纯文本")
                if headers.get("content-encoding","identity").lower() not in ("","identity"):raise WebError("网页压缩格式不支持")
                return status,headers,body
        conn=(_PinnedHTTPS if p.scheme=="https" else _PinnedHTTP)(p.hostname,port,ip,8)
        try:
            # No cookies, authorization, proxy or account identity. Never POST.
            uri=p.path+("?" +p.query if p.query else "")
            conn.request("GET",uri,headers={"User-Agent":"ZDesk-Local/1.0 public-document-reader","Accept":"text/html,text/plain;q=0.9","Accept-Encoding":"identity","Connection":"close"})
            resp=conn.getresponse()
            headers={k.casefold():v for k,v in resp.getheaders()}
            if resp.status in (301,302,303,307,308):return resp.status,headers,b""
            if resp.status!=200:raise WebError("公开网页未返回可读内容（HTTP %d），不会重复提交或绕过限制"%resp.status)
            if headers.get("content-encoding","identity").lower() not in ("","identity"):raise WebError("网页压缩格式不支持")
            if not headers.get("content-type","").lower().startswith(("text/html","text/plain","application/xhtml+xml")):raise WebError("仅支持公开 HTML 或纯文本资料")
            data=resp.read(MAX_BYTES+1)
            if len(data)>MAX_BYTES:raise WebError("公开页面超出安全读取大小")
            return resp.status,headers,data
        except WebError:raise
        except (OSError,http.client.HTTPException) as exc:last=exc
        finally:conn.close()
    raise WebError("无法访问公开网页；可在浏览器手动打开，不虚构资料") from last

class TextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True);self.skip=0;self.parts=[];self.title=[];self.in_title=False;self.links=[];self.href=None;self.anchor=[]
    def handle_starttag(self,tag,attrs):
        if tag in ("script","style","noscript","svg","iframe","template","form","head"):self.skip+=1
        if tag=="title":self.in_title=True
        if tag in ("p","li","h1","h2","h3","br","article","main","section","div"):self.parts.append("\n")
        if tag=="a":
            self.href=dict(attrs).get("href");self.anchor=[]
    def handle_endtag(self,tag):
        if tag in ("script","style","noscript","svg","iframe","template","form","head"):self.skip=max(0,self.skip-1)
        if tag=="title":self.in_title=False
        if tag=="a":
            if self.href and self.anchor:self.links.append((self.href," ".join(self.anchor)[:150]))
            self.href=None;self.anchor=[]
        if tag in ("p","li","h1","h2","h3","br","article","main","section","div"):self.parts.append("\n")
    def handle_data(self,data):
        if self.in_title:self.title.append(data)
        if self.skip:return
        if len(self.parts)<MAX_TEXT*2:self.parts.append(data)
        if self.href:self.anchor.append(data)

def fetch(url,cancelled=lambda:False,get=get_once):
    current=clean_url(url)
    for _ in range(4):
        if cancelled():raise WebError("已停止")
        status,headers,data=get(current,cancelled)
        if status in (301,302,303,307,308):
            if "location" not in headers:raise WebError("无效网页跳转")
            current=clean_url(urljoin(current,headers["location"]));continue
        if status!=200:raise WebError("网页读取失败")
        content_type=headers.get("content-type","")
        charset=re.search(r"charset=([a-zA-Z0-9._-]+)",content_type)
        try:raw=data.decode(charset[1] if charset else "utf-8","replace")
        except LookupError:raw=data.decode("utf-8","replace")
        if "text/plain" in content_type:
            title=urlsplit(current).hostname;body=raw;links=[]
        else:
            parser=TextParser();parser.feed(raw);title=" ".join(parser.title).strip();body="".join(parser.parts);links=parser.links
        body=re.sub(r"[ \t]+"," ",body)
        body=re.sub(r"\n\s*\n+","\n",body).strip()[:MAX_TEXT]
        # Authentication/rate-limit/captcha pages aren't sources.
        if len(body)<35 or re.search(r"verify (?:that )?you are human|captcha|too many requests|验证你是人类|访问频繁|访问受限",title+" "+body[:500],re.I):
            raise WebError("没有获得可读公开资料（可能有登录、限额或验证限制）")
        return {"url":current,"title":title[:150],"text":body,"links":links[:80]}
    raise WebError("网页跳转过多，已停止")

def search_public(query,cancelled=lambda:False,fetcher=fetch):
    """Public anonymous search; no provider account or AI request. Respect blocks."""
    if not isinstance(query,str) or not 2<=len(query.strip())<=180:raise WebError("请提供明确的公开搜索主题")
    if re.search(r"密码|密钥|身份证|银行卡|password|api[_ -]?key|access[_ -]?token|secret|[A-Za-z]:[\\/]",query,re.I):
        raise WebError("搜索主题疑似包含隐私或本地路径，未联网")
    page=fetcher("https://www.bing.com/search?q="+quote_plus(query.strip()),cancelled)
    # Search URLs can redirect to tracking links; only literal public destination
    # addresses are eligible. Do not blindly follow opaque redirect URLs.
    links=[];seen=set()
    for href,title in page.get("links",[]):
        candidate=urljoin(page["url"],href)
        parsed=urlsplit(candidate)
        # Search engine result wrappers can carry a literal encoded public
        # destination. Decode locally and validate it; never call tracking links.
        if parsed.hostname and parsed.hostname.endswith(".bing.com") and parsed.path=="/ck/a":
            value=parse_qs(parsed.query).get("u",[""])[0]
            if value.startswith("a1"):
                try:candidate=base64.urlsafe_b64decode(value[2:]+"="*((-len(value[2:]))%4)).decode("utf-8")
                except (ValueError,UnicodeError):continue
            else:continue
        try:target=clean_url(candidate)
        except WebError:continue
        if urlsplit(target).hostname.endswith("bing.com") or target in seen or len(title)<8:continue
        seen.add(target);links.append((target,title))
        if len(links)>=3:break
    if not links:raise WebError("公开搜索未返回可验证来源，不使用搜索摘要或虚构资料")
    return links

def research(query,cancelled=lambda:False,progress=lambda _:None,fetcher=fetch):
    links=search_public(query,cancelled,fetcher)
    docs=[]
    for url,title in links:
        if cancelled():break
        try:
            progress("正在读取公开资料："+title[:60]);doc=fetcher(url,cancelled)
            docs.append({k:doc[k] for k in ("url","title","text")})
        except WebError:continue
        if len(docs)>=2:break
    if not docs:raise WebError("搜索结果无法回读，未获取可核验的来源")
    return docs
