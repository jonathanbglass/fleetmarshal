"""DNS TXT lookup using the system resolver.

Domain verification runs inside Lambda, which has no third-party DNS
library. Queries go to the nameservers in resolv.conf (the Amazon
resolver when Lambda is outside a VPC).
"""
import socket
import struct


class DNSLookupError(Exception):
    """The resolver did not return a usable answer."""


def system_nameservers(path="/etc/resolv.conf"):
    """Return nameserver addresses from a resolver configuration file."""
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError as exc:
        raise DNSLookupError("No DNS resolver is configured") from exc
    servers = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "nameserver" and parts[1] not in servers:
            servers.append(parts[1])
    if not servers:
        raise DNSLookupError("No DNS resolver is configured")
    return servers


def lookup_txt_records(name, nameservers=None, timeout=2.0):
    """Return TXT strings for ``name``. An empty list means no TXT record.

    NXDOMAIN is an empty list. Timeouts and SERVFAIL raise DNSLookupError.
    At most two nameservers are tried.
    """
    query_name = name.strip().rstrip(".").lower()
    if not query_name:
        raise DNSLookupError("DNS name is empty")
    servers = list(nameservers) if nameservers is not None else system_nameservers()
    if not servers:
        raise DNSLookupError("No DNS resolver is configured")
    errors = []
    for server in servers[:2]:
        try:
            return _lookup_one(query_name, server, timeout)
        except DNSLookupError as exc:
            errors.append(str(exc))
    detail = errors[-1] if errors else "lookup failed"
    raise DNSLookupError(detail)


def parse_txt_response(packet, expected_id):
    """Parse TXT rdata from a DNS response. NXDOMAIN returns an empty list."""
    if len(packet) < 12:
        raise DNSLookupError("DNS response is too short")
    response_id, flags, questions, answers, _authority, _additional = struct.unpack(
        "!HHHHHH", packet[:12]
    )
    if response_id != expected_id:
        raise DNSLookupError("DNS response id did not match")
    if (flags & 0x8000) == 0:
        raise DNSLookupError("DNS response is not an answer")
    rcode = flags & 0x000F
    if rcode == 3:
        return []
    if rcode != 0:
        raise DNSLookupError(f"DNS lookup failed (rcode {rcode})")
    offset = 12
    for _ in range(questions):
        _, offset = _read_name(packet, offset)
        offset += 4
    texts = []
    for _ in range(answers):
        _, offset = _read_name(packet, offset)
        if offset + 10 > len(packet):
            raise DNSLookupError("DNS answer is truncated")
        rtype, rclass, _ttl, rdlength = struct.unpack("!HHIH", packet[offset:offset + 10])
        offset += 10
        if offset + rdlength > len(packet):
            raise DNSLookupError("DNS rdata is truncated")
        rdata = packet[offset:offset + rdlength]
        offset += rdlength
        if rtype == 16 and rclass == 1:
            texts.append(_decode_txt(rdata))
    return texts


def _lookup_one(name, server, timeout):
    import secrets
    tid = secrets.randbelow(65536)
    query = _build_query(tid, name)
    packet = _exchange(server, query, timeout)
    return parse_txt_response(packet, tid)


def _build_query(tid, name):
    header = struct.pack("!HHHHHH", tid, 0x0100, 1, 0, 0, 0)
    return header + _encode_name(name) + struct.pack("!HH", 16, 1)


def _encode_name(name):
    labels = name.rstrip(".").split(".")
    if not labels or any(label == "" for label in labels):
        raise DNSLookupError("DNS name is invalid")
    out = b""
    for label in labels:
        raw = label.encode("ascii")
        if len(raw) > 63:
            raise DNSLookupError("DNS label is too long")
        out += bytes([len(raw)]) + raw
    return out + b"\x00"


def _exchange(server, query, timeout):
    family = socket.AF_INET6 if ":" in server else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout)
        sock.sendto(query, (server, 53))
        data, _addr = sock.recvfrom(4096)
    except socket.timeout as exc:
        raise DNSLookupError("DNS lookup timed out") from exc
    except OSError as exc:
        raise DNSLookupError("DNS lookup failed") from exc
    finally:
        sock.close()
    if len(data) >= 3 and (data[2] & 0x02):
        return _exchange_tcp(server, query, timeout, family)
    return data


def _exchange_tcp(server, query, timeout, family):
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect((server, 53))
        sock.sendall(struct.pack("!H", len(query)) + query)
        length = struct.unpack("!H", _recv_exact(sock, 2))[0]
        if length < 12 or length > 8192:
            raise DNSLookupError("DNS response is too large")
        return _recv_exact(sock, length)
    except socket.timeout as exc:
        raise DNSLookupError("DNS lookup timed out") from exc
    except OSError as exc:
        raise DNSLookupError("DNS lookup failed") from exc
    finally:
        sock.close()


def _recv_exact(sock, size):
    chunks = []
    remaining = size
    while remaining:
        chunk = sock.recv(remaining)
        if not chunk:
            raise DNSLookupError("DNS response is truncated")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _read_name(packet, offset, seen=None):
    if seen is None:
        seen = set()
    labels = []
    jumped = False
    end = offset
    while True:
        if offset >= len(packet):
            raise DNSLookupError("DNS name is truncated")
        if offset in seen:
            raise DNSLookupError("DNS name pointer loops")
        seen.add(offset)
        length = packet[offset]
        if length == 0:
            if not jumped:
                end = offset + 1
            break
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(packet):
                raise DNSLookupError("DNS name pointer is truncated")
            pointer = ((length & 0x3F) << 8) | packet[offset + 1]
            if pointer >= len(packet):
                raise DNSLookupError("DNS name pointer is out of range")
            if not jumped:
                end = offset + 2
            offset = pointer
            jumped = True
            continue
        if length & 0xC0:
            raise DNSLookupError("DNS name uses an unsupported label")
        offset += 1
        if offset + length > len(packet):
            raise DNSLookupError("DNS name is truncated")
        labels.append(packet[offset:offset + length].decode("ascii"))
        offset += length
        if not jumped:
            end = offset
    return ".".join(labels), end


def _decode_txt(rdata):
    parts = []
    index = 0
    while index < len(rdata):
        size = rdata[index]
        index += 1
        if index + size > len(rdata):
            raise DNSLookupError("DNS TXT rdata is truncated")
        parts.append(rdata[index:index + size].decode("utf-8"))
        index += size
    return "".join(parts)
