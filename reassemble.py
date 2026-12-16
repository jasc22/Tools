#!/usr/bin/env python3
"""
Reassemble files sent by Invoke-DnsExfilTest.ps1 from DNS query logs.

Query layout produced by the client:

    <seq>.<total>.<base32chunk>.<session>.<domain...>
    start.<nameB32>.<size>.<sha8>.<session>.<domain...>
    end.<sha8>.<session>.<domain...>

Each data label is base32-encoded independently, so chunks are decoded one at
a time and ordered by <seq>.

Usage:
    python3 reassemble.py -f dns_queries.log -o ./out
    grep 'ex.lab.example.com' dns.log | python3 reassemble.py -o ./out

Accepts any text containing FQDNs: BIND/Unbound query logs, dns_log_server.py
output, Suricata EVE DNS events, tcpdump strings, etc.
"""
import argparse
import base64
import hashlib
import os
import re
import sys

QNAME_RE   = re.compile(r'(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}')
SESSION_RE = re.compile(r'^[0-9a-f]{8}$')
B32_RE     = re.compile(r'^[a-z2-7]+$')


def b32dec(label):
    """Decode an unpadded base32 label (case-insensitive)."""
    s = label.upper().rstrip('=')
    s += '=' * ((8 - len(s) % 8) % 8)
    return base64.b32decode(s)


class Session:
    def __init__(self):
        self.chunks   = {}      # seq -> base32 label
        self.total    = 0       # highest advertised chunk count
        self.name     = None    # base32 filename (start marker)
        self.size     = None    # declared byte size (start marker)
        self.sha8     = None    # sha256 prefix (start marker)
        self.end_sha8 = None    # sha256 prefix (end marker)


def parse_line(line, sessions):
    for m in QNAME_RE.finditer(line):
        labels = m.group(0).rstrip('.').lower().split('.')
        n = len(labels)

        # start.<nameB32>.<size>.<sha8>.<session>.<domain...>
        if n >= 6 and labels[0] == 'start' and SESSION_RE.match(labels[4]):
            s = sessions.setdefault(labels[4], Session())
            s.name, s.sha8 = labels[1], labels[3]
            if labels[2].isdigit():
                s.size = int(labels[2])
        # end.<sha8>.<session>.<domain...>
        elif n >= 4 and labels[0] == 'end' and SESSION_RE.match(labels[2]):
            s = sessions.setdefault(labels[2], Session())
            s.end_sha8 = labels[1]
        # <seq>.<total>.<base32chunk>.<session>.<domain...>
        elif (n >= 5 and labels[0].isdigit() and labels[1].isdigit()
              and B32_RE.match(labels[2]) and SESSION_RE.match(labels[3])):
            s = sessions.setdefault(labels[3], Session())
            s.chunks[int(labels[0])] = labels[2]
            s.total = max(s.total, int(labels[1]) + 1)


def parse_stream(stream, sessions):
    for line in stream:
        parse_line(line, sessions)


def main():
    ap = argparse.ArgumentParser(
        description='Reassemble DNS-exfil-test files from DNS query logs.')
    ap.add_argument('-f', '--file', default='-',
                    help='log file containing FQDNs (default: stdin)')
    ap.add_argument('-o', '--outdir', default='exfil_out',
                    help='directory for reassembled files (default: ./exfil_out)')
    args = ap.parse_args()

    sessions = {}
    if args.file == '-':
        parse_stream(sys.stdin, sessions)
    else:
        with open(args.file, 'r', errors='replace') as f:
            parse_stream(f, sessions)

    if not sessions:
        sys.exit('no recognizable sessions found in input')

    os.makedirs(args.outdir, exist_ok=True)
    verified = 0

    for sid, s in sorted(sessions.items()):
        if not s.chunks:
            print(f'[{sid}] no data chunks (markers only) - skipped')
            continue

        total   = max(s.total, max(s.chunks) + 1)
        missing = [i for i in range(total) if i not in s.chunks]
        data    = b''.join(b32dec(s.chunks[i]) for i in sorted(s.chunks))
        digest  = hashlib.sha256(data).hexdigest()
        expect  = (s.sha8 or s.end_sha8 or '').lower()

        name = f'session_{sid}'
        if s.name:
            try:
                name = b32dec(s.name).decode('ascii', 'replace').replace(os.sep, '_')
            except Exception:
                pass
        outpath = os.path.join(args.outdir, name)
        if os.path.exists(outpath):     # avoid clobbering an earlier session
            root, ext = os.path.splitext(name)
            outpath = os.path.join(args.outdir, f'{root}.{sid}{ext}')

        with open(outpath, 'wb') as f:
            f.write(data)

        if missing:
            status = 'INCOMPLETE'
        elif expect and not digest.startswith(expect):
            status = 'HASH-MISMATCH'
        elif s.size is not None and s.size != len(data):
            status = 'SIZE-MISMATCH'
        else:
            status = 'OK'
            verified += 1

        note = (f'  missing={missing[:8]}{"..." if len(missing) > 8 else ""}'
                if missing else '')
        size_note = f' (declared {s.size})' if s.size is not None else ''
        print(f'[{sid}] {status:13s} chunks={len(s.chunks)}/{total} '
              f'size={len(data)}{size_note} sha256={digest[:8]}.. -> {outpath}{note}')

    print(f'\n{verified} session(s) fully reassembled and hash-verified.')


if __name__ == '__main__':
    main()
