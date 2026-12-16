"""Offline fetch tests. urllib and http.client use in-memory responses and fake DNS."""
import io
import socket
import ssl
import urllib.request
from unittest.mock import Mock

import pytest

from onscreenonly import targets
from onscreenonly.targets import TargetError, resolve


def _dns(*ips):
    return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))
            for ip in ips]


def _response(body=b"", ctype="text/plain", redirect=None):
    status = "302 Found" if redirect else "200 OK"
    headers = "Content-Type: %s\r\nContent-Length: %d\r\n" % (ctype, len(body))
    if redirect:
        headers += "Location: %s\r\n" % redirect
    sock = Mock()
    sock.makefile.return_value = io.BytesIO(("HTTP/1.1 %s\r\n%s\r\n" % (status, headers)).encode() + body)
    return sock


@pytest.fixture(autouse=True)
def network(monkeypatch):
    dns = Mock(return_value=_dns("1.1.1.1"))
    connect = Mock(side_effect=[])
    tls = Mock(side_effect=lambda sock, server_hostname: sock)
    monkeypatch.setattr(socket, "getaddrinfo", dns)
    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", tls)
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    return dns, connect, tls


def test_public_mode_pins_ips_and_preserves_host_and_tls(network, monkeypatch):
    dns, connect, tls = network
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {"https": "http://proxy.test:80"})
    dns.side_effect = [_dns("1.1.1.1", "8.8.8.8"), _dns("1.0.0.1")]
    first = _response(redirect="http://second.test/page")
    second = _response(b"hello")
    connect.side_effect = [OSError("unreachable"), first, second]
    url = "https://first.test:8443/docs"
    assert resolve(url, allow_private=False) == [(url, "hello", "md")]
    assert [a.args[0] for a in dns.call_args_list] == ["first.test", "second.test"]
    assert [a.args[0] for a in connect.call_args_list] == [
        ("1.1.1.1", 8443), ("8.8.8.8", 8443), ("1.0.0.1", 80)]
    tls.assert_called_once_with(first, server_hostname="first.test")
    assert b"Host: first.test:8443\r\n" in first.sendall.call_args.args[0]
    assert b"Host: second.test\r\n" in second.sendall.call_args.args[0]


@pytest.mark.parametrize("answer", [
    OSError("unresolved"), [], _dns("1.1.1.1", "10.1.2.3"), _dns("100.64.0.1"),
    _dns("224.0.0.1"), _dns("::1"), _dns("::ffff:127.0.0.1"), _dns("fec0::1"),
])
def test_public_mode_rejects_unresolved_and_non_public_dns(network, answer):
    dns, connect, _ = network
    dns.side_effect = [answer]
    with pytest.raises(TargetError):
        resolve("https://docs.test", allow_private=False)
    connect.assert_not_called()


@pytest.mark.parametrize("target", ["github:org/project", "npm:@org/package", "pypi:package"])
def test_registry_redirect_must_be_public(network, target):
    dns, connect, _ = network
    dns.side_effect = [_dns("1.1.1.1"), _dns("127.0.0.1")]
    connect.side_effect = [_response(redirect="https://other.test/")]
    with pytest.raises(TargetError, match="private"):
        resolve(target, allow_private=False, allow_files=False)
    assert connect.call_count == 1


@pytest.mark.parametrize("allow_private", [False, True])
def test_github_auth_is_only_for_initial_explicit_readme_request(network, monkeypatch, allow_private):
    _, connect, _ = network
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    url = "https://api.github.com/repos/org/project/readme"
    requests = [_response(redirect="https://api.github.com/repos/org/next/readme"),
                _response(b'{"content":"aGk=\\n"}'),
                _response(('<link rel="stylesheet" href="%s">' % url).encode(), "text/html"),
                _response(b".x{}", "text/css")]
    connect.side_effect = requests
    assert resolve("github:org/project", allow_private=allow_private, allow_files=False)[0][1] == "hi"
    page = resolve(url, allow_private=allow_private, allow_files=False, require_css=True)
    assert page[0][1] == "<style>.x{}</style>"
    headers = [s.sendall.call_args.args[0] for s in requests]
    assert b"Authorization: Bearer test-token\r\n" in headers[0]
    assert not any(b"Authorization:" in h for h in headers[1:])


@pytest.mark.parametrize("href", ["http://127.0.0.1/style.css", "https://[bad", "file:///style.css"])
def test_stylesheet_failures_are_optional_or_fatal(network, href):
    _, connect, _ = network
    page = ('<link rel="stylesheet" href="%s"><p>hello</p>' % href).encode()
    connect.side_effect = [_response(page, "Text/HTML"), _response(page, "text/html")]
    url = "https://docs.test"
    assert resolve(url, allow_private=False) == [(url, "<p>hello</p>", "html")]
    with pytest.raises(TargetError, match="^could not load all linked stylesheets$"):
        resolve(url, allow_private=False, require_css=True)
    assert connect.call_count == 2


@pytest.mark.parametrize(("target", "body"), [
    ("github:org/project", b'{"content":"%%%"}'), ("github:org/project", b'{"content":[]}'),
    ("npm:package", b"invalid"), ("npm:package", b'{"readme":123}'),
    ("pypi:package", b"[]"), ("pypi:package", b'{"info":null}'),
])
def test_invalid_registry_responses_are_target_errors(network, target, body):
    _, connect, _ = network
    connect.side_effect = [_response(body)]
    with pytest.raises(TargetError):
        resolve(target, allow_private=False)


@pytest.mark.parametrize("target", [
    "http://[", "https://", "https://docs.test:bad/", "github:org/..", "npm:\ud800",
])
def test_invalid_target_is_rejected_before_connect(network, target):
    _, connect, _ = network
    with pytest.raises(TargetError):
        resolve(target, allow_private=False)
    connect.assert_not_called()


def test_declared_charset_is_respected_or_reported(network):
    _, connect, _ = network
    connect.side_effect = [_response(b"caf\xe9", 'text/plain; Charset="iso-8859-1"'),
                           _response(b"", "text/plain; charset=not-a-charset")]
    assert resolve("https://docs.test", allow_private=False)[0][1] == "café"
    with pytest.raises(TargetError, match="charset"):
        resolve("https://docs.test", allow_private=False)
