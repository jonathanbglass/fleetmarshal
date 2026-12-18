"""TXT parsing for domain verification. No network."""
import struct

import pytest

from common.dns_txt import DNSLookupError, lookup_txt_records, parse_txt_response, system_nameservers


def _name(value):
    out = b""
    for label in value.split("."):
        raw = label.encode("ascii")
        out += bytes([len(raw)]) + raw
    return out + b"\x00"


def _packet(tid, rcode, answers):
    header = struct.pack("!HHHHHH", tid, 0x8180 | rcode, 1, len(answers), 0, 0)
    question = _name("example.com") + struct.pack("!HH", 16, 1)
    body = b""
    for text in answers:
        encoded = text.encode("utf-8")
        rdata = bytes([len(encoded)]) + encoded
        body += b"\xc0\x0c" + struct.pack("!HHIH", 16, 1, 60, len(rdata)) + rdata
    return header + question + body


def test_parse_txt_answer_and_nxdomain():
    packet = _packet(7, 0, ["fleetmarshal-domain-verification=token"])
    assert parse_txt_response(packet, 7) == ["fleetmarshal-domain-verification=token"]
    assert parse_txt_response(_packet(7, 3, []), 7) == []
    with pytest.raises(DNSLookupError):
        parse_txt_response(packet, 8)
    with pytest.raises(DNSLookupError):
        parse_txt_response(_packet(7, 2, []), 7)


def test_parse_rejects_a_pointer_loop():
    header = struct.pack("!HHHHHH", 1, 0x8180, 1, 1, 0, 0)
    question = _name("example.com") + struct.pack("!HH", 16, 1)
    # Answer name points at itself.
    answer_at = 12 + len(question)
    pointer = struct.pack("!H", 0xC000 | answer_at)
    rdata = b"\x02ok"
    answer = pointer + struct.pack("!HHIH", 16, 1, 60, len(rdata)) + rdata
    with pytest.raises(DNSLookupError):
        parse_txt_response(header + question + answer, 1)


def test_lookup_uses_the_response_id(monkeypatch, tmp_path):
    resolv = tmp_path / "resolv.conf"
    resolv.write_text("nameserver 192.0.2.1\nnameserver 192.0.2.1\n")
    assert system_nameservers(resolv) == ["192.0.2.1"]

    def exchange(_server, query, _timeout):
        tid = struct.unpack("!H", query[:2])[0]
        return _packet(tid, 0, ["ok"])

    monkeypatch.setattr("common.dns_txt._exchange", exchange)
    assert lookup_txt_records("Example.COM", nameservers=["192.0.2.1"]) == ["ok"]


def test_missing_resolver_file(tmp_path):
    with pytest.raises(DNSLookupError):
        system_nameservers(tmp_path / "missing.conf")
