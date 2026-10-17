"""Real local CONNECT/TLS transport checks; no external provider calls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import select
import socket
import socketserver
import ssl
import threading

import httpx
import pytest

from studio.network_profiles import NetworkProfileService, diagnostic_failure


class MemoryKeyring:
    def __init__(self):self.values={}
    def set_password(self,service,key,value):self.values[service,key]=value
    def get_password(self,service,key):return self.values.get((service,key))


@contextmanager
def running_server(server):
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:yield server
    finally:server.shutdown();server.server_close();thread.join(2)


@pytest.fixture
def tls_routes(tmp_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    cert=tmp_path/'localhost.pem';key=tmp_path/'localhost.key'
    private=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'localhost')])
    now=datetime.now(timezone.utc)
    certificate=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(private.public_key())
                 .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
                 .not_valid_after(now+timedelta(days=1)).add_extension(x509.SubjectAlternativeName([
                     x509.DNSName('localhost'),x509.DNSName('route-check.invalid')]),critical=False)
                 .add_extension(x509.BasicConstraints(ca=True,path_length=None),critical=True).sign(private,hashes.SHA256()))
    cert.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key.write_bytes(private.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    received=[];routes=[[],[]]
    class Destination(BaseHTTPRequestHandler):
        protocol_version='HTTP/1.1'
        def do_GET(self):
            received.append({'path':self.path,'ip':self.client_address[0],'auth':self.headers.get('Authorization')})
            body=json.dumps({'ip':self.client_address[0]}).encode()
            self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        def log_message(self,*args):pass
    target=ThreadingHTTPServer(('127.0.0.1',0),Destination);target.daemon_threads=True
    server_context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);server_context.load_cert_chain(cert,key)
    target.socket=server_context.wrap_socket(target.socket,server_side=True)
    def proxy_handler(index):
        class Proxy(BaseHTTPRequestHandler):
            protocol_version='HTTP/1.1'
            def do_CONNECT(self):
                routes[index].append({'destination':self.path,'auth':self.headers.get('Proxy-Authorization')})
                host,port=self.path.rsplit(':',1)
                with socket.create_connection((host,int(port)),timeout=5,source_address=(f'127.0.0.{index+2}',0)) as upstream:
                    self.send_response(200,'Connection established');self.end_headers();self.close_connection=True
                    while True:
                        readable,_,_=select.select([self.connection,upstream],[],[],5)
                        if not readable:return
                        for source in readable:
                            payload=source.recv(65536)
                            if not payload:return
                            (upstream if source is self.connection else self.connection).sendall(payload)
            def log_message(self,*args):pass
        return Proxy
    proxies=[ThreadingHTTPServer(('127.0.0.1',0),proxy_handler(i)) for i in range(2)]
    for proxy in proxies:proxy.daemon_threads=True
    with running_server(target),running_server(proxies[0]),running_server(proxies[1]):
        yield {'endpoint':f'https://localhost:{target.server_port}','cert':cert,'proxies':proxies,'routes':routes,'received':received}


def make_profiles(tmp_path,routes):
    service=NetworkProfileService(tmp_path/'state',secret_store=MemoryKeyring())
    profiles=[service.save({'label':f'Channel route {i}','mode':'proxy','host':'127.0.0.1','port':p.server_port,'username':f'user-{i}','password':f'private-{i}'}) for i,p in enumerate(routes['proxies'])]
    return service,profiles


def test_https_connect_hundred_jobs_keep_routes_tokens_and_frozen_versions(tmp_path,tls_routes):
    service,profiles=make_profiles(tmp_path,tls_routes)
    snapshots=[service.snapshot(p['id']) for p in profiles];trust=ssl.create_default_context(cafile=str(tls_routes['cert']))
    def run(index):
        route=index%2
        with service.client_for(snapshots[route],f'channel-{route}',f'oauth-{route}',verify=trust) as client:
            response=client.get(tls_routes['endpoint']+f'/channel-{route}/job-{index}',headers={'Authorization':f'Bearer channel-token-{route}'})
            response.raise_for_status();return route,response.json()['ip']
    with ThreadPoolExecutor(max_workers=8) as pool:actual=list(pool.map(run,range(100)))
    assert all(address==f'127.0.0.{route+2}' for route,address in actual)
    assert [len(route) for route in tls_routes['routes']]==[50,50]
    for request in tls_routes['received']:
        route=0 if '/channel-0/' in request['path'] else 1
        assert request['ip']==f'127.0.0.{route+2}' and request['auth']==f'Bearer channel-token-{route}'
    service.save({'label':'edited','mode':'proxy','host':'127.0.0.1','port':tls_routes['proxies'][1].server_port},profiles[0]['id'])
    service.delete(profiles[0]['id'])
    with service.client_for(snapshots[0],verify=trust) as client:assert client.get(tls_routes['endpoint']+'/resumed-upload').json()['ip']=='127.0.0.2'


def test_ip_check_uses_working_tls_transport_without_oauth(tmp_path,tls_routes,monkeypatch):
    service,profiles=make_profiles(tmp_path,tls_routes)
    endpoint=tls_routes['endpoint']+'/ip-check';monkeypatch.setattr('studio.network_profiles.IP_DIAGNOSTIC_ENDPOINT',endpoint)
    factory=service.client_for;trust=ssl.create_default_context(cafile=str(tls_routes['cert']))
    monkeypatch.setattr(service,'client_for',lambda *a,**kw:factory(*a,verify=trust,**kw))
    reports=[service.test(p['id']) for p in profiles]
    assert [r['ip'] for r in reports]==['127.0.0.2','127.0.0.3']
    assert all(r['ok'] and r['endpoint']==endpoint and r['direct_fallback'] is False for r in reports)
    assert all(request['auth'] is None for request in tls_routes['received'])
    assert all(r['oauth_browser_covered'] is False and r['observation_only'] for r in reports)
    assert service.list()[0]['last_check']['endpoint']==endpoint


def test_untrusted_tls_never_falls_back_to_direct(tmp_path,tls_routes,monkeypatch):
    service,profiles=make_profiles(tmp_path,tls_routes)
    monkeypatch.setattr('studio.network_profiles.IP_DIAGNOSTIC_ENDPOINT',tls_routes['endpoint']+'/ip-check')
    report=service.test(profiles[0]['id'])
    assert not report['ok'] and report['error']=='tls'
    assert len(tls_routes['routes'][0])==1 and tls_routes['routes'][1]==[] and tls_routes['received']==[]
    assert 'private-0' not in json.dumps(report) and 'user-0' not in json.dumps(report)


def test_socks5_remote_dns_transmits_hostname_and_keeps_tls_verification(tmp_path,tls_routes,monkeypatch):
    destinations=[]
    class Socks(socketserver.BaseRequestHandler):
        def handle(self):
            def read(count):
                result=b''
                while len(result)<count:
                    data=self.request.recv(count-len(result))
                    if not data:raise EOFError()
                    result+=data
                return result
            assert read(1)==b'\x05'
            methods=read(read(1)[0]);assert 0 in methods
            self.request.sendall(b'\x05\x00')
            assert read(4)==b'\x05\x01\x00\x03' # Domain name, not local DNS IP.
            hostname=read(read(1)[0]).decode();port=int.from_bytes(read(2),'big')
            destinations.append((hostname,port))
            with socket.create_connection(('127.0.0.1',port),timeout=5) as upstream:
                self.request.sendall(b'\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00')
                while True:
                    readable,_,_=select.select([self.request,upstream],[],[],5)
                    if not readable:return
                    for source in readable:
                        payload=source.recv(65536)
                        if not payload:return
                        (upstream if source is self.request else self.request).sendall(payload)
    server=socketserver.ThreadingTCPServer(('127.0.0.1',0),Socks);server.daemon_threads=True
    resolver=socket.getaddrinfo
    def no_local_resolution(host,*a,**kw):
        if host in ('route-check.invalid',b'route-check.invalid'):
            pytest.fail('Remote SOCKS destination must not be resolved on the client')
        return resolver(host,*a,**kw)
    monkeypatch.setattr(socket,'getaddrinfo',no_local_resolution)
    service=NetworkProfileService(tmp_path/'socks-state')
    profile=service.save({'label':'Remote DNS','mode':'proxy','scheme':'socks5','host':'127.0.0.1','port':server.server_address[1]})
    port=int(tls_routes['endpoint'].rsplit(':',1)[1])
    trust=ssl.create_default_context(cafile=str(tls_routes['cert']))
    with running_server(server),service.client_for(service.snapshot(profile['id']),verify=trust) as client:
        response=client.get(f'https://route-check.invalid:{port}/socks-working-operation')
        assert response.status_code==200
    assert destinations==[('route-check.invalid',port)]
    assert service.snapshot(profile['id'])['dns']=='remote'


@pytest.mark.parametrize('cause,expected',[(socket.gaierror(socket.EAI_NONAME,'secret endpoint'),'dns'),(ssl.SSLCertVerificationError('secret TLS URL'),'tls'),(ConnectionRefusedError('secret endpoint'),'connection_refused'),(TimeoutError('secret endpoint'),'timeout')])
def test_wrapped_transport_categories(cause,expected):
    wrapped=httpx.ConnectError('https://user:password@proxy/');wrapped.__cause__=cause
    assert diagnostic_failure(wrapped)==(expected,None)


@pytest.mark.parametrize('status,expected',[(401,'endpoint_auth'),(403,'endpoint_forbidden'),(407,'proxy_auth'),(429,'rate_limited'),(503,'endpoint_server_error')])
def test_http_denials_are_distinct_from_network_failures_and_sanctions(tmp_path,monkeypatch,status,expected):
    service=NetworkProfileService(tmp_path);profile=service.save({'label':'Direct'})
    monkeypatch.setattr(service,'client_for',lambda *a,**kw:httpx.Client(transport=httpx.MockTransport(lambda request:httpx.Response(status,json={'error':'secret-not-for-report'}))))
    report=service.test(profile['id'])
    assert report['error']==expected and report['http_status']==status
    assert 'secret-not-for-report' not in json.dumps(report)
    if status==403:assert 'не подтверждение ограничения канала' in report['message']


def test_proxy_auth_and_missing_secret_have_distinct_redacted_errors(tmp_path,monkeypatch):
    service=NetworkProfileService(tmp_path,secret_store=MemoryKeyring())
    profile=service.save({'label':'Private','mode':'proxy','host':'localhost','username':'secret-user','password':'secret-password'})
    service._secret_store.values.clear()
    assert service.test(profile['id'])['error']=='credentials_missing'
    def reject(*a,**kw):raise httpx.ProxyError('407 Proxy Authentication Required https://secret-user:secret-password@localhost')
    monkeypatch.setattr(service,'client_for',reject)
    report=service.test(profile['id'])
    assert report['error']=='proxy_auth' and report['http_status']==407
    assert 'secret-user' not in json.dumps(report) and 'secret-password' not in json.dumps(report)
