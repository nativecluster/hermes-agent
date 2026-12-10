"""Records the hosts each server in Hermes's MCP catalog (optional-mcps/, until Hermes 1.0
removed it, #148223: run it in a 0.22 tree)
needs Hermes itself to reach, for NativeCluster's gate, which opens a
tunnel only to a host the manifest names: the server, its authorization
server's metadata, and its token, registration and revocation endpoints
(RFC 9728, then RFC 8414 or OpenID discovery). The authorization page is
the person's browser's, not Hermes's, and is recorded apart. Run from the
fork's root on a Mac with the internet (never inside the sandbox):

    python3 -I nativecluster/dev/probe_mcp_hosts.py > nativecluster/mcp-hosts.json

A server whose URL is the person's own (a template) or on this Mac is left
out: no manifest can name its host.
"""
import concurrent.futures
import datetime
import glob
import json
import os
import re
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, "")
try:
    import yaml
except ImportError:
    sys.exit("needs PyYAML: run it with the package's python")


def get(url, timeout=10):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "nativecluster-probe"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read(200000)
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read(20000)
    except Exception as e:
        return None, {}, str(e).encode()


def host(u):
    return urllib.parse.urlparse(u).hostname


def probe(name, m):
    url = m["transport"]["url"]
    auth = (m.get("auth") or {}).get("type") or "none"
    out = {"name": name, "url": url, "auth": auth, "hermes": sorted({host(url)}), "browser": []}
    if auth != "oauth":
        return out
    u = urllib.parse.urlparse(url)
    _, h, _ = get(url)
    m2 = re.search(r'resource_metadata="([^"]+)"', h.get("WWW-Authenticate", "") or h.get("www-authenticate", ""))
    prm = None
    for c in ([m2.group(1)] if m2 else []) + [f"{u.scheme}://{u.netloc}/.well-known/oauth-protected-resource{u.path}",
                                              f"{u.scheme}://{u.netloc}/.well-known/oauth-protected-resource"]:
        st, _, b = get(c)
        if st == 200:
            try:
                prm = json.loads(b)
            except ValueError:
                continue
            out["hermes"].append(host(c))
            break
    for a in ((prm or {}).get("authorization_servers") or [f"{u.scheme}://{u.netloc}"])[:2]:
        au = urllib.parse.urlparse(a)
        for c in (f"{au.scheme}://{au.netloc}/.well-known/oauth-authorization-server{au.path.rstrip('/')}",
                  f"{au.scheme}://{au.netloc}/.well-known/oauth-authorization-server",
                  f"{a.rstrip('/')}/.well-known/openid-configuration"):
            st, _, b = get(c)
            if st != 200:
                continue
            try:
                md = json.loads(b)
            except ValueError:
                continue
            out["hermes"].append(host(c))
            for k in ("token_endpoint", "registration_endpoint", "revocation_endpoint"):
                if md.get(k):
                    out["hermes"].append(host(md[k]))
            if md.get("authorization_endpoint"):
                out["browser"].append(host(md["authorization_endpoint"]))
            out["registers_itself"] = bool(md.get("registration_endpoint"))
            break
        else:
            out.setdefault("unanswered", []).append(a)
    out["hermes"] = sorted(set(filter(None, out["hermes"])))
    out["browser"] = sorted(set(out["browser"]))
    return out


def main():
    rows = []
    for f in sorted(glob.glob("optional-mcps/*/manifest.yaml")):
        m = yaml.safe_load(open(f, encoding="utf-8"))
        url = ((m.get("transport") or {}).get("url")) or ""
        if not url.startswith("https://") or "${" in url:
            continue
        rows.append((os.path.basename(os.path.dirname(f)), m))
    with concurrent.futures.ThreadPoolExecutor(12) as ex:
        servers = list(ex.map(lambda r: probe(*r), rows))
    json.dump({"probed": datetime.date.today().isoformat(), "servers": servers}, sys.stdout, indent=1)
    print()


main()
