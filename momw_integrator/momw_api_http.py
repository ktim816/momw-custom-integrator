"""HTTP transport of the Modding-OpenMW API (brief 17 split).

Connect-deadline urlopen, the abort registry, the body cap, the GET helpers
and the per-run GraphQL request budget. Imports no other momw_api layer:
the gitlab layer and the core call these helpers, never the reverse.
"""

import gzip
import json
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request

__all__ = [
    "USER_AGENT",
    "brief_error",
    "CONNECT_DEADLINE_S",
    "open_url",
    "_ABORT",
    "_LIVE",
    "_LIVE_LOCK",
    "abort_requests",
    "reset_abort",
    "MAX_BODY",
    "read_body",
    "_get",
    "_get_json",
    "_fetch_text",
    "COLD_BUDGET",
    "WARM_BUDGET",
    "_RUN",
    "_run",
    "_enter_transport",
    "degraded_fallback",
    "transport_requests",
    "_degrade",
]

USER_AGENT = "momw-custom-integrator/1.0 (+https://gitlab.com/modding-openmw)"


def brief_error(exc):
    """Short human reason for a failed request: no errno, no urlopen wrapper,
    no URL (owner 12-09). Unknown exceptions keep their own message."""
    if isinstance(exc, urllib.error.HTTPError):
        return "HTTP %s" % exc.code
    reason = getattr(exc, "reason", None)
    if isinstance(reason, socket.gaierror) or isinstance(exc, socket.gaierror):
        return "DNS lookup failed"
    if isinstance(reason, ConnectionRefusedError):
        return "connection refused"
    if isinstance(reason, ssl.SSLError):
        return "TLS handshake failed"
    if isinstance(reason, (socket.timeout, TimeoutError)) or isinstance(
        exc, (socket.timeout, TimeoutError)
    ):
        return "timed out"
    if isinstance(reason, OSError):
        return reason.strerror or "network error"
    if isinstance(exc, urllib.error.URLError):
        return str(reason) if reason is not None else "network error"
    return str(exc)


# getaddrinfo ignores the socket timeout, so the open (DNS + connect + TLS +
# response headers) runs in a daemon thread joined for CONNECT_DEADLINE_S.
# Once it returns, the transfer is bounded only by the per-recv socket timeout:
# a slow download is never cut mid-stream (owner 12-09).
CONNECT_DEADLINE_S = 30


def open_url(req, timeout, connect_s=None):
    """urlopen with a connect-phase deadline; URLError on connect timeout so
    every existing OSError/URLError handler keeps working."""
    if connect_s is None:
        connect_s = CONNECT_DEADLINE_S
    if _ABORT.is_set():
        raise urllib.error.URLError("network connection lost")
    box = []

    def work():
        try:
            box.append(urllib.request.urlopen(req, timeout=timeout))
        except Exception as exc:
            box.append(exc)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    deadline = time.monotonic() + connect_s
    while not box:
        thread.join(0.2)
        if _ABORT.is_set():
            raise urllib.error.URLError("network connection lost")
        if time.monotonic() >= deadline:
            raise urllib.error.URLError("connect timed out after %d s" % connect_s)
    result = box[0]
    if isinstance(result, Exception):
        raise result
    return result


_ABORT = threading.Event()
_LIVE = set()
_LIVE_LOCK = threading.Lock()


def abort_requests():
    """Network lost: interrupt every in-flight connect and read at once.

    shutdown() is what wakes a blocked recv; close() alone leaves the reading
    thread parked until its socket timeout (owner 12-09).
    """
    _ABORT.set()
    with _LIVE_LOCK:
        live = list(_LIVE)
    for resp in live:
        raw = getattr(getattr(resp, "fp", None), "raw", None)
        sock = getattr(raw, "_sock", None)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def reset_abort():
    """Network restored: new requests fail on their own merits again."""
    _ABORT.clear()


# Above any legitimate catalog response; an unbounded read could exhaust
# the 8 GiB host.
MAX_BODY = 64 * 1024 * 1024


def read_body(resp):
    """resp.read() registered for abort_requests, so a lost network surfaces
    as one short reason instead of an EOF or errno surprise mid-transfer.
    A body over MAX_BODY fails with a short reason instead of being read."""
    with _LIVE_LOCK:
        _LIVE.add(resp)
    try:
        raw = resp.read(MAX_BODY + 1)
    except Exception as exc:
        if _ABORT.is_set():
            raise urllib.error.URLError("network connection lost") from exc
        raise
    finally:
        with _LIVE_LOCK:
            _LIVE.discard(resp)
    if _ABORT.is_set():
        raise urllib.error.URLError("network connection lost")
    if len(raw) > MAX_BODY:
        raise urllib.error.URLError("response too large")
    return raw


def _get(url, timeout=10, accept="application/json"):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "Accept-Encoding": "gzip",
        },
    )
    with open_url(req, timeout) as resp:
        payload = read_body(resp)
        if resp.headers.get("Content-Encoding") == "gzip":
            payload = gzip.decompress(payload)
        return payload.decode("utf-8", "replace")


def _get_json(url, timeout=10):
    return json.loads(_get(url, timeout=timeout))


def _fetch_text(url):
    """GET one document as text, transparently decompressing gzip."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Encoding": "gzip",
        },
    )
    with open_url(request, timeout=10) as reply:
        payload = read_body(reply)
        if reply.headers.get("Content-Encoding") == "gzip":
            payload = gzip.decompress(payload)
        return payload.decode("utf-8", "replace")


# GraphQL request budget per run (brief 53): the first transport entry pins
# cold <= COLD_BUDGET queries, warm <= WARM_BUDGET; a breach is an explicit
# error. The REST fallback is degraded and exempt.
COLD_BUDGET = 3
WARM_BUDGET = 2

# ---------- transport run state (brief 53) ----------
_RUN = threading.local()


def _run():
    state = getattr(_RUN, "state", None)
    if state is None:
        state = {
            "req": 0, "budget": None, "cold": False, "degraded": False,
            "cl": {}, "cl_oid": {}, "cl_fetched": {}, "cl_errors": {},
        }
        _RUN.state = state
    return state


def _enter_transport(cold):
    """The first transport entry of a run pins its budget: cold <= COLD_BUDGET
    GraphQL queries, warm <= WARM_BUDGET. Later calls in the same run share it."""
    run = _run()
    if run["budget"] is None:
        run["cold"] = bool(cold)
        run["budget"] = COLD_BUDGET if cold else WARM_BUDGET


def degraded_fallback():
    """True when this run engaged the REST fallback for repository data.
    The GUI and the CLI report it explicitly; it is never a silent stale."""
    return _run()["degraded"]


def transport_requests():
    """GraphQL queries issued by this run. The REST fallback is degraded and
    exempt from the GraphQL budget: tree + ledger + raw cannot fit it."""
    return _run()["req"]


def _degrade():
    _run()["degraded"] = True